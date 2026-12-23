"""
state_store.py
--------------
Persistenter Zustand in einfachen Dateien unter data/ (nicht im Git-Repo, enthält
persönliche Depotdaten). Nichts davon muss von Hand gepflegt werden.

  inbox.jsonl              Rohnachrichten aus Telegram, noch nicht ausgewertet
  feedback_log.jsonl       bereits ausgewertete Rohnachrichten (Archiv)
  decisions.jsonl          strukturierte Entscheidungen (gekauft, zu riskant, ...)
  proposals.jsonl          jeder gemachte Vorschlag mit Kurs zum Zeitpunkt (Track Record)
  real_positions.yaml      echte Positionen, abgeleitet aus "gekauft/verkauft"-Feedback
  trade_republic_excludes.yaml  Ticker, die dort laut Feedback nicht handelbar sind
  telegram_offset.json     bis wohin Telegram-Updates schon gelesen wurden
"""

import json
import os
from datetime import date, datetime, timezone

import yaml


# ---------- Hilfsfunktionen ----------

def _ensure_parent(path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)


def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def append_jsonl(path: str, rows: list[dict]) -> None:
    if not rows:
        return
    _ensure_parent(path)
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def _load_yaml(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or default


def _save_yaml(path: str, data: dict) -> None:
    _ensure_parent(path)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


# ---------- Telegram: Offset und Inbox ----------

def load_telegram_offset(path: str) -> int:
    if not os.path.exists(path):
        return 0
    with open(path, "r", encoding="utf-8") as f:
        return int(json.load(f).get("last_update_id", 0))


def save_telegram_offset(path: str, last_update_id: int) -> None:
    _ensure_parent(path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"last_update_id": last_update_id}, f)


def read_inbox(path: str) -> list[dict]:
    return read_jsonl(path)


def archive_inbox(inbox_path: str, archive_path: str) -> None:
    """Verschiebt ausgewertete Nachrichten ins Archiv und leert die Inbox."""
    append_jsonl(archive_path, read_jsonl(inbox_path))
    if os.path.exists(inbox_path):
        os.remove(inbox_path)


# ---------- Vorschläge (Track Record) ----------

def log_proposals(path: str, proposals: list[dict]) -> None:
    today = date.today().isoformat()
    append_jsonl(path, [
        {
            "proposed_at": today,
            "symbol": p["symbol"],
            "region": p.get("region"),
            "price_at_proposal": p.get("real_price") or p.get("believed_current_price"),
            "price_verified": bool(p.get("verified")),
            "target_price": p["target_price"],
            "horizon_days": p["horizon_days"],
            "confidence": p["confidence"],
        }
        for p in proposals
    ])


def latest_proposal(proposals: list[dict], symbol: str) -> dict | None:
    matches = [p for p in proposals if p["symbol"] == symbol]
    return matches[-1] if matches else None


def build_track_record(proposals: list[dict], price_fn, max_items: int = 15) -> str:
    """
    Kursentwicklung seit dem Vorschlag, als Text für den Prompt. `price_fn(symbol)`
    liefert den aktuellen Kurs oder None. Misst nur Kursverläufe, keine Handelsergebnisse.
    """
    recent = proposals[-max_items:]
    if not recent:
        return "Noch keine früheren Vorschläge."
    prices: dict[str, float | None] = {}
    lines = []
    for p in recent:
        sym = p["symbol"]
        if sym not in prices:
            prices[sym] = price_fn(sym)
        start, now = p.get("price_at_proposal"), prices[sym]
        days = (date.today() - date.fromisoformat(p["proposed_at"])).days
        if start and now:
            chg = (now / start - 1) * 100
            reached = " (Kursziel erreicht)" if now >= p["target_price"] else ""
            lines.append(
                f"- {p['proposed_at']} {sym}: Konfidenz {p['confidence']:.0%}, Ziel {p['target_price']} "
                f"in {p['horizon_days']} Tagen -> nach {days} Tagen {chg:+.1f}%{reached}"
            )
        else:
            lines.append(f"- {p['proposed_at']} {sym}: Konfidenz {p['confidence']:.0%}, aktueller Kurs unbekannt")
    return "\n".join(lines)


# ---------- Positionen und Entscheidungen ----------

def load_positions(path: str) -> list[dict]:
    return _load_yaml(path, {"positions": []}).get("positions", [])


def held_symbols(positions: list[dict]) -> set[str]:
    return {p["symbol"] for p in positions}


def describe_positions_for_prompt(positions: list[dict]) -> list[dict]:
    """Echte Positionen mit Haltedauer und ursprünglichem Plan, damit Claude Resttage einschätzen kann."""
    out = []
    for p in positions:
        days_held = None
        if p.get("added_at"):
            days_held = (date.today() - date.fromisoformat(str(p["added_at"]))).days
        out.append({
            "symbol": p["symbol"],
            "source": "real",
            "days_held": days_held,
            "qty": p.get("qty"),
            "buy_price": p.get("buy_price"),
            "original_horizon_days": p.get("original_horizon_days"),
            "original_target_price": p.get("original_target_price"),
        })
    return out


def load_excludes(path: str) -> set[str]:
    return set(_load_yaml(path, {"excluded_symbols": []}).get("excluded_symbols", []))


def apply_decisions(paths: dict, decisions: list[dict], proposals: list[dict]) -> dict:
    """
    Wendet Entscheidungen deterministisch an:
      bought -> Position anlegen (mit Plan aus dem letzten Vorschlag)
      sold -> Position entfernen
      not_available_on_trade_republic -> Ausschlussliste
    Alle Entscheidungen werden zusätzlich im decisions-Log gespeichert.
    """
    positions = {p["symbol"]: p for p in load_positions(paths["positions"])}
    excludes = load_excludes(paths["excludes"])
    today = date.today().isoformat()
    summary = {"added": [], "removed": [], "excluded": []}

    for d in decisions:
        sym = d["symbol"]
        if d["decision"] == "bought" and sym:
            plan = latest_proposal(proposals, sym) or {}
            positions[sym] = {
                "symbol": sym,
                "qty": d.get("qty"),
                "buy_price": d.get("price"),
                "added_at": today,
                "original_horizon_days": plan.get("horizon_days"),
                "original_target_price": plan.get("target_price"),
                "note": d.get("note", ""),
            }
            summary["added"].append(sym)
        elif d["decision"] == "sold" and sym:
            if positions.pop(sym, None) is not None:
                summary["removed"].append(sym)
        elif d["decision"] == "not_available_on_trade_republic" and sym:
            excludes.add(sym)
            summary["excluded"].append(sym)

    _save_yaml(paths["positions"], {"positions": list(positions.values())})
    _save_yaml(paths["excludes"], {"excluded_symbols": sorted(excludes)})
    append_jsonl(paths["decisions"], [{**d, "decided_at": today} for d in decisions])
    return summary


def summarize_decisions(path: str, max_items: int = 40) -> str:
    """Letzte Entscheidungen als Text für den Prompt (Basis des In-Context-Learnings)."""
    rows = read_jsonl(path)[-max_items:]
    if not rows:
        return "Noch kein Feedback vorhanden."
    labels = {
        "bought": "gekauft", "sold": "verkauft", "skipped": "übersprungen", "too_risky": "als zu riskant bewertet",
        "not_available_on_trade_republic": "auf Trade Republic nicht handelbar", "comment": "Kommentar",
    }
    lines = []
    for r in rows:
        who = r["symbol"] or "allgemein"
        note = f" ({r['note']})" if r.get("note") else ""
        lines.append(f"- {r.get('decided_at', '')} {who}: {labels.get(r['decision'], r['decision'])}{note}")
    return "\n".join(lines)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
