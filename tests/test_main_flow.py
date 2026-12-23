"""End-to-End-Test des Wochenlaufs mit simulierten Diensten (kein Netzwerk, keine Keys)."""

import json
import sys
from types import SimpleNamespace

import pytest

import main
import state_store as ss


def _proposal(symbol, region="US", price=100.0, target=106.0, conf=0.7):
    return {
        "symbol": symbol, "region": region, "believed_current_price": price, "target_price": target,
        "horizon_days": 28, "confidence": conf, "catalyst": "Earnings", "reasoning": "r", "key_risk": "k",
        "validation_note": "",
    }


@pytest.fixture
def env(tmp_path, monkeypatch, config):
    config["state"]["dir"] = "data"
    monkeypatch.setattr(main, "BASE_DIR", tmp_path)
    paths = main.build_paths(config)

    sent, orders = [], []

    # Alpaca-Ersatz
    client = SimpleNamespace(get_account=lambda: SimpleNamespace(equity="100000", last_equity="100000"))
    fake_executor = SimpleNamespace(
        get_trading_client=lambda: client,
        get_current_positions=lambda c: {"PAPERHELD": 3.0},
        get_open_order_symbols=lambda c: {"buy": set(), "sell": set()},
        execute_buy=lambda c, p, price, cfg: orders.append(("buy", p["symbol"], price)) or {"symbol": p["symbol"], "status": "submitted"},
        execute_sell=lambda c, s: orders.append(("sell", s)) or {"symbol": s, "status": "submitted"},
    )
    monkeypatch.setitem(sys.modules, "executor", fake_executor)

    # Claude-Ersatz: Recherche liefert 4 Ideen, darunter eine unrealistische (AMD-Fall)
    analysis = {
        "market_commentary": "Test-Lage",
        "new_proposals": [
            _proposal("GOOD"),
            _proposal("AMD", price=500, target=730),
            _proposal("RHM.DE", region="DE", price=1145, target=1200, conf=0.8),
            _proposal("HELD"),
        ],
        "position_reviews": [
            {"symbol": "PAPERHELD", "recommendation": "sell", "confidence": 0.7, "recommended_remaining_days": 0,
             "reasoning": "r", "key_risk": "k"},
            {"symbol": "HELD", "recommendation": "hold", "confidence": 0.6, "recommended_remaining_days": 20,
             "reasoning": "r", "key_risk": "k"},
        ],
        "memo": "memo", "sources": [],
    }
    monkeypatch.setattr(main.ai_analyst, "research_and_propose", lambda *a, **k: analysis)
    monkeypatch.setattr(main.ai_analyst, "validate_with_real_data", lambda props, market, model: props)
    monkeypatch.setattr(main.ai_analyst, "interpret_feedback", lambda msgs, recent, model: [
        {"symbol": "HELD", "decision": "bought", "qty": 2, "price": 50.0, "note": "gekauft"},
    ])

    market = {
        "GOOD": {"current_price": 100.0, "pct_change_5d": 1.0, "pct_change_30d": 3.0},
        "AMD": {"current_price": 500.0, "pct_change_5d": -6.0, "pct_change_30d": -18.0},
        "RHM.DE": None,  # nicht verifizierbar
        "HELD": {"current_price": 50.0, "pct_change_5d": 0.0, "pct_change_30d": 0.0},
    }
    monkeypatch.setattr(main.data_fetcher, "ground_candidates", lambda props: market)
    monkeypatch.setattr(main.data_fetcher, "price_for_track_record", lambda s: None)

    # Telegram-Ersatz: eine neue Nachricht im Posteingang
    monkeypatch.setattr(main.telegram_bot, "get_new_messages", lambda off: ([{"text": "HELD gekauft, 2 Stück zu 50"}], 9))
    monkeypatch.setattr(main.telegram_bot, "send_message", lambda text: sent.append(text))

    return SimpleNamespace(config=config, paths=paths, sent=sent, orders=orders, executor=fake_executor)


def test_full_weekly_run(env):
    main.run_weekly(env.config, env.paths, dry_run=False)

    # Feedback wurde ausgewertet: Position angelegt, Inbox archiviert, Offset gespeichert
    assert ss.held_symbols(ss.load_positions(env.paths["positions"])) == {"HELD"}
    assert ss.read_inbox(env.paths["inbox"]) == []
    assert ss.load_telegram_offset(env.paths["offset"]) == 9

    # Paper: nur das verifizierte, realistische US-Ticker "GOOD" wird gekauft, PAPERHELD verkauft.
    # AMD (unrealistisch), RHM.DE (nicht US) und HELD (schon gehalten) bleiben außen vor.
    assert ("buy", "GOOD", 100.0) in env.orders and ("sell", "PAPERHELD") in env.orders
    assert [o for o in env.orders if o[0] == "buy"] == [("buy", "GOOD", 100.0)]

    # Telegram: genau eine Nachricht mit GOOD und RHM.DE (mit Warnung), ohne AMD und ohne HELD als Kaufidee
    assert len(env.sent) == 1
    msg = env.sent[0]
    assert "🟢 GOOD" in msg and "🟢 RHM.DE" in msg and "nicht verifiziert" in msg
    assert "🟢 AMD" not in msg and "🟢 HELD" not in msg
    assert "HALTEN HELD" in msg and "noch ca. 20 Tage" in msg

    # Vorschläge fürs Track Record gespeichert, Lauf-Log geschrieben
    logged = {p["symbol"] for p in ss.read_jsonl(env.paths["proposals"])}
    assert logged == {"GOOD", "RHM.DE"}  # HELD wird nie erneut vorgeschlagen
    import os
    assert len(os.listdir(env.paths["logs"])) == 1


def test_open_orders_prevent_duplicate_orders(env):
    """Zweiter Lauf, bevor die Orders des ersten ausgeführt sind: weder doppelt kaufen noch doppelt verkaufen."""
    env.executor.get_open_order_symbols = lambda c: {"buy": {"GOOD"}, "sell": {"PAPERHELD"}}
    main.run_weekly(env.config, env.paths, dry_run=False)
    assert env.orders == []
    assert len(env.sent) == 1 and "🟢 GOOD" not in env.sent[0]


def test_low_confidence_idea_is_neither_bought_nor_sent(env, monkeypatch):
    low = [_proposal("GOOD", conf=0.47)]
    monkeypatch.setattr(main.ai_analyst, "validate_with_real_data", lambda props, market, model: low)
    main.run_weekly(env.config, env.paths, dry_run=False)
    assert [o for o in env.orders if o[0] == "buy"] == []
    assert "🟢" not in env.sent[0] and "1 Idee(n) lagen unter der Mindestkonfidenz" in env.sent[0]


def test_rejected_order_does_not_abort_run(env):
    def boom(*a):
        raise RuntimeError("asset not tradable")

    env.executor.execute_buy = boom
    main.run_weekly(env.config, env.paths, dry_run=False)
    assert env.orders == [("sell", "PAPERHELD")] and len(env.sent) == 1


def test_dry_run_changes_nothing(env, capsys):
    main.run_weekly(env.config, env.paths, dry_run=True)
    assert env.sent == [] and env.orders == []
    assert not (ss.read_jsonl(env.paths["proposals"]))
    assert "TELEGRAM-NACHRICHT" in capsys.readouterr().out


def test_failed_feedback_interpretation_keeps_inbox(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("API down")

    monkeypatch.setattr(main.ai_analyst, "interpret_feedback", boom)
    main.run_weekly(env.config, env.paths, dry_run=False)
    assert len(ss.read_inbox(env.paths["inbox"])) == 1  # nächste Woche erneut versuchen
    assert len(env.sent) == 1  # Wochenbericht kommt trotzdem


def test_kill_switch_stops_run(env):
    (main.BASE_DIR / "STOP").write_text("")
    main.run_weekly(env.config, env.paths, dry_run=False)
    assert env.sent == [] and env.orders == []


def test_collect_stores_messages_and_offset(env):
    n = main.collect_feedback(env.paths)
    assert n == 1
    assert ss.read_inbox(env.paths["inbox"])[0]["text"].startswith("HELD gekauft")
    assert ss.load_telegram_offset(env.paths["offset"]) == 9
    assert "notiert" in env.sent[0]


def test_failure_sends_telegram_alert(env, monkeypatch):
    def boom(*a, **k):
        raise ValueError("kaputt")

    monkeypatch.setattr(main.ai_analyst, "research_and_propose", boom)
    monkeypatch.setattr(sys, "argv", ["main.py", "run"])
    monkeypatch.setattr(main, "load_config", lambda: env.config)
    monkeypatch.setattr(main, "load_dotenv", lambda *a, **k: None)
    with pytest.raises(SystemExit) as exc:
        main.main()
    assert exc.value.code == 1
    assert any("fehlgeschlagen" in m and "ValueError" in m for m in env.sent)

    # Auch der abgebrochene Lauf hinterlässt einen Log, inklusive des schon ausgewerteten Feedbacks
    logs = list((main.BASE_DIR / "data" / "logs").glob("*.json"))
    assert len(logs) == 1
    entry = json.loads(logs[0].read_text(encoding="utf-8"))
    assert entry["error"] == "ValueError: kaputt" and entry["feedback"]["applied"]["added"] == ["HELD"]
