"""
main.py
-------
Einstiegspunkt.

  python main.py              Wochenlauf (Recherche, Prüfung, Paper-Trades, Telegram)
  python main.py run --dry-run  wie oben, aber ohne Orders, ohne Telegram-Versand
  python main.py collect      nur Telegram-Feedback einsammeln (täglich ausführen,
                              Telegram vergisst ungelesene Nachrichten nach ~24 h)

Ablauf des Wochenlaufs:
  1. Kill-Switch und Tagesverlust-Limit prüfen
  2. Feedback aus Telegram holen und auswerten -> Positionen/Entscheidungen aktualisieren
  3. Claude: Websuche-Recherche -> strukturierte Vorschläge + Review gehaltener Positionen
  4. Echte Marktdaten laden, Claude korrigiert, Code prüft Realismus (risk_guard)
  5. Paper-Konto handelt automatisch (nur verifizierte US-Ticker)
  6. Telegram-Nachricht mit Ideen fürs echte Konto
"""

import argparse
import json
import logging
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

import ai_analyst
import data_fetcher
import risk_guard
import state_store
import telegram_bot
from report import format_weekly_message

BASE_DIR = Path(__file__).resolve().parent
log = logging.getLogger("agent")


def load_config() -> dict:
    with open(BASE_DIR / "config.yaml", "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_paths(config: dict) -> dict:
    d = BASE_DIR / config["state"]["dir"]
    return {
        "dir": str(d),
        "positions": str(d / "real_positions.yaml"),
        "excludes": str(d / "trade_republic_excludes.yaml"),
        "decisions": str(d / "decisions.jsonl"),
        "proposals": str(d / "proposals.jsonl"),
        "offset": str(d / "telegram_offset.json"),
        "inbox": str(d / "inbox.jsonl"),
        "feedback_log": str(d / "feedback_log.jsonl"),
        "logs": str(d / "logs"),
    }


def try_order(fn, symbol: str, *args) -> dict:
    """Eine abgelehnte Order darf weder die übrigen Orders noch Nachricht und Log verhindern."""
    try:
        return fn(*args)
    except Exception as e:
        log.warning("Paper-Order für %s fehlgeschlagen: %s", symbol, e)
        return {"symbol": symbol, "status": "error", "reason": str(e)}


def write_run_log(paths: dict, entry: dict) -> str:
    os.makedirs(paths["logs"], exist_ok=True)
    name = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S") + ".json"
    path = os.path.join(paths["logs"], name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(entry, f, indent=2, ensure_ascii=False, default=str)
    return path


# ---------------------------------------------------------------- collect

def collect_feedback(paths: dict, acknowledge: bool = True) -> int:
    """Holt neue Telegram-Nachrichten in die Inbox. Offset wird sofort gespeichert."""
    offset = state_store.load_telegram_offset(paths["offset"])
    messages, new_offset = telegram_bot.get_new_messages(offset)
    state_store.append_jsonl(paths["inbox"], messages)
    state_store.save_telegram_offset(paths["offset"], new_offset)
    if messages and acknowledge:
        telegram_bot.send_message(f"📥 {len(messages)} Nachricht(en) notiert. Auswertung im nächsten Wochenlauf.")
    return len(messages)


def process_inbox(config: dict, paths: dict, run_log: dict) -> None:
    """Wertet gesammeltes Feedback aus. Schlägt die Auswertung fehl, bleibt die Inbox für den nächsten Lauf erhalten."""
    inbox = state_store.read_inbox(paths["inbox"])
    if not inbox:
        return
    try:
        recent = state_store.read_jsonl(paths["proposals"])[-10:]
        decisions = ai_analyst.interpret_feedback(inbox, recent, config["claude_model"])
        summary = state_store.apply_decisions(paths, decisions, state_store.read_jsonl(paths["proposals"]))
        state_store.archive_inbox(paths["inbox"], paths["feedback_log"])
        run_log["feedback"] = {"messages": len(inbox), "decisions": decisions, "applied": summary}
    except Exception as e:
        log.warning("Feedback-Auswertung fehlgeschlagen, wird nächste Woche erneut versucht: %s", e)
        run_log["feedback"] = {"error": str(e)}


# -------------------------------------------------------------------- run

def run_weekly(config: dict, paths: dict, dry_run: bool) -> None:
    run_log: dict = {"started_at": state_store.now_iso(), "dry_run": dry_run}
    try:
        _run_steps(config, paths, dry_run, run_log)
    except Exception as e:
        # Auch abgebrochene Läufe protokollieren, mit allem, was bis dahin feststand.
        run_log["error"] = f"{type(e).__name__}: {e}"
        write_run_log(paths, run_log)
        raise


def _run_steps(config: dict, paths: dict, dry_run: bool, run_log: dict) -> None:
    if risk_guard.check_kill_switch(str(BASE_DIR)):
        log.info("Kill-Switch (Datei STOP) aktiv. Kein Lauf.")
        return

    paper = config["paper_trading"]["enabled"]
    client = None
    paper_held: set[str] = set()
    pending_sells: set[str] = set()
    if paper:
        import executor  # lazy: Alpaca-Handelsclient nur, wenn gebraucht

        client = executor.get_trading_client()
        if risk_guard.check_daily_loss_limit(client.get_account(), config):
            log.info("Tagesverlust-Limit des Paper-Kontos erreicht. Kein Lauf.")
            return
        # Offene Kauforders zählen als gehalten, sonst würde ein zweiter Lauf doppelt kaufen.
        open_orders = executor.get_open_order_symbols(client)
        paper_held = set(executor.get_current_positions(client)) | open_orders["buy"]
        pending_sells = open_orders["sell"]

    # --- Feedback
    if not dry_run:
        collect_feedback(paths, acknowledge=False)
        process_inbox(config, paths, run_log)

    real_positions = state_store.load_positions(paths["positions"])
    real_held = state_store.held_symbols(real_positions)
    held_for_prompt = state_store.describe_positions_for_prompt(real_positions) + [
        {"symbol": s, "source": "paper"} for s in sorted(paper_held)
    ]

    # --- Recherche (Claude + Websuche)
    track_record = state_store.build_track_record(
        state_store.read_jsonl(paths["proposals"]), data_fetcher.price_for_track_record,
    )
    analysis = ai_analyst.research_and_propose(
        held_for_prompt,
        state_store.summarize_decisions(paths["decisions"]),
        track_record,
        config["claude_model"],
        max_candidates=config["research"]["max_new_candidates"],
        max_searches=config["research"]["max_web_searches"],
    )
    run_log["analysis"] = analysis

    # Bereits gehaltene Aktien (echt oder Paper) werden nie erneut vorgeschlagen, auch nicht,
    # wenn Claude trotz Anweisung eine nennt. Diese Regel liegt im Code, nicht nur im Prompt.
    already_held = real_held | paper_held
    analysis["new_proposals"] = [p for p in analysis["new_proposals"] if p["symbol"] not in already_held]

    # --- Prüfung gegen echte Daten
    market = data_fetcher.ground_candidates(analysis["new_proposals"])
    revised = ai_analyst.validate_with_real_data(analysis["new_proposals"], market, config["claude_model"])
    accepted, rejected = risk_guard.apply_realism_checks(revised, market, config)
    run_log.update({"market_data": market, "revised": revised, "accepted": accepted, "rejected": rejected})
    for r in rejected:
        log.info("Verworfen: %s (%s)", r["symbol"], "; ".join(r["reject_reasons"]))

    # --- Gleis A: Paper-Konto
    paper_results = []
    if paper and not dry_run:
        for p in risk_guard.filter_for_paper_execution(accepted, config, paper_held):
            paper_results.append(try_order(executor.execute_buy, p["symbol"], client, p, p["real_price"], config))
        for r in analysis["position_reviews"]:
            if r["recommendation"] == "sell" and r["symbol"] in paper_held - pending_sells:
                paper_results.append(try_order(executor.execute_sell, r["symbol"], client, r["symbol"]))
    run_log["paper_results"] = paper_results

    # --- Gleis B: Telegram fürs echte Konto
    excludes = state_store.load_excludes(paths["excludes"])
    buy_ideas = risk_guard.filter_for_notification(accepted, config, real_held, excludes)
    min_confidence = config["notification"]["min_confidence"]
    low_confidence = [p for p in accepted if p["confidence"] < min_confidence]
    real_reviews = [r for r in analysis["position_reviews"] if r["symbol"] in real_held]
    message = format_weekly_message(
        analysis["market_commentary"], buy_ideas, real_reviews,
        rejected_count=len(rejected), review_hold=config["notification"]["include_hold_reviews"],
        low_confidence_count=len(low_confidence),
    )
    run_log["telegram_message"] = message

    if dry_run:
        print("\n----- TELEGRAM-NACHRICHT (Dry-Run, nicht gesendet) -----\n" + message)
    else:
        telegram_bot.send_message(message)
        state_store.log_proposals(paths["proposals"], accepted)

    path = write_run_log(paths, run_log)
    log.info("Lauf fertig: %d Paper-Orders, %d Ideen gesendet. Log: %s", sum(r["status"] == "submitted" for r in paper_results), len(buy_ideas), path)


# ------------------------------------------------------------------- main

def main() -> None:
    # Umgeleitete Ausgabe nutzt unter Windows cp1252 und würde an Emojis scheitern.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    load_dotenv(BASE_DIR / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    parser = argparse.ArgumentParser(description="Wöchentlicher Aktien-Recherche-Agent")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "collect"])
    parser.add_argument("--dry-run", action="store_true", help="keine Orders, kein Telegram-Versand")
    args = parser.parse_args()

    config = load_config()
    paths = build_paths(config)
    os.makedirs(paths["dir"], exist_ok=True)

    try:
        if args.command == "collect":
            n = collect_feedback(paths)
            log.info("%d neue Nachricht(en) eingesammelt.", n)
        else:
            run_weekly(config, paths, args.dry_run)
    except Exception as e:
        log.error("Lauf fehlgeschlagen: %s", e)
        traceback.print_exc()
        if not args.dry_run:
            try:
                telegram_bot.send_message(f"⚠️ Agent-Lauf fehlgeschlagen: {type(e).__name__}: {str(e)[:300]}")
            except Exception as alert_error:
                log.error("Fehlermeldung konnte nicht per Telegram gesendet werden: %s", alert_error)
        sys.exit(1)


if __name__ == "__main__":
    main()
