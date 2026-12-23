from datetime import date, timedelta

import state_store as ss


def _paths(tmp_path):
    d = tmp_path
    return {
        "positions": str(d / "pos.yaml"), "excludes": str(d / "ex.yaml"),
        "decisions": str(d / "dec.jsonl"), "proposals": str(d / "prop.jsonl"),
        "inbox": str(d / "inbox.jsonl"), "feedback_log": str(d / "fb.jsonl"),
        "offset": str(d / "off.json"),
    }


def test_bought_creates_position_with_plan_from_last_proposal(tmp_path):
    paths = _paths(tmp_path)
    proposals = [{"symbol": "AAPL", "horizon_days": 42, "target_price": 230.0}]
    decisions = [{"symbol": "AAPL", "decision": "bought", "qty": 5, "price": 210.0, "note": "gekauft"}]
    summary = ss.apply_decisions(paths, decisions, proposals)

    assert summary["added"] == ["AAPL"]
    pos = ss.load_positions(paths["positions"])[0]
    assert pos["qty"] == 5 and pos["original_horizon_days"] == 42 and pos["original_target_price"] == 230.0


def test_sold_removes_position(tmp_path):
    paths = _paths(tmp_path)
    ss.apply_decisions(paths, [{"symbol": "AAPL", "decision": "bought", "qty": 1, "note": ""}], [])
    summary = ss.apply_decisions(paths, [{"symbol": "AAPL", "decision": "sold", "note": ""}], [])
    assert summary["removed"] == ["AAPL"] and ss.load_positions(paths["positions"]) == []


def test_trade_republic_unavailable_goes_to_excludes(tmp_path):
    paths = _paths(tmp_path)
    ss.apply_decisions(paths, [{"symbol": "ENR.DE", "decision": "not_available_on_trade_republic", "note": ""}], [])
    assert ss.load_excludes(paths["excludes"]) == {"ENR.DE"}


def test_opinions_do_not_change_portfolio_but_are_remembered(tmp_path):
    paths = _paths(tmp_path)
    ss.apply_decisions(paths, [
        {"symbol": "TSM", "decision": "too_risky", "note": "Taiwan-Risiko"},
        {"symbol": "", "decision": "comment", "note": "keine Rüstungsaktien"},
    ], [])
    assert ss.load_positions(paths["positions"]) == []
    text = ss.summarize_decisions(paths["decisions"])
    assert "TSM" in text and "Taiwan-Risiko" in text and "keine Rüstungsaktien" in text


def test_summarize_without_feedback(tmp_path):
    assert "Noch kein Feedback" in ss.summarize_decisions(str(tmp_path / "none.jsonl"))


def test_inbox_is_archived_after_processing(tmp_path):
    paths = _paths(tmp_path)
    ss.append_jsonl(paths["inbox"], [{"text": "AAPL gekauft"}])
    assert len(ss.read_inbox(paths["inbox"])) == 1
    ss.archive_inbox(paths["inbox"], paths["feedback_log"])
    assert ss.read_inbox(paths["inbox"]) == []
    assert ss.read_jsonl(paths["feedback_log"])[0]["text"] == "AAPL gekauft"


def test_telegram_offset_roundtrip(tmp_path):
    p = str(tmp_path / "sub" / "off.json")
    assert ss.load_telegram_offset(p) == 0
    ss.save_telegram_offset(p, 42)
    assert ss.load_telegram_offset(p) == 42


def test_positions_for_prompt_include_days_held(tmp_path):
    added = (date.today() - timedelta(days=10)).isoformat()
    out = ss.describe_positions_for_prompt([
        {"symbol": "AAPL", "added_at": added, "original_horizon_days": 42, "qty": 5},
    ])
    assert out[0]["days_held"] == 10 and out[0]["original_horizon_days"] == 42


def test_track_record_reports_performance(tmp_path):
    proposed = (date.today() - timedelta(days=14)).isoformat()
    proposals = [
        {"proposed_at": proposed, "symbol": "UP", "price_at_proposal": 100.0, "target_price": 108.0,
         "horizon_days": 28, "confidence": 0.7},
        {"proposed_at": proposed, "symbol": "DOWN", "price_at_proposal": 100.0, "target_price": 110.0,
         "horizon_days": 28, "confidence": 0.8},
        {"proposed_at": proposed, "symbol": "NONE", "price_at_proposal": 50.0, "target_price": 55.0,
         "horizon_days": 28, "confidence": 0.6},
    ]
    prices = {"UP": 109.0, "DOWN": 92.0}
    text = ss.build_track_record(proposals, prices.get)
    assert "UP" in text and "+9.0%" in text and "Kursziel erreicht" in text
    assert "-8.0%" in text
    assert "aktueller Kurs unbekannt" in text


def test_track_record_empty():
    assert "Noch keine" in ss.build_track_record([], lambda s: None)


def test_log_proposals_stores_verified_price(tmp_path):
    path = str(tmp_path / "prop.jsonl")
    ss.log_proposals(path, [{
        "symbol": "NVDA", "region": "US", "real_price": 204.0, "believed_current_price": 190.0,
        "verified": True, "target_price": 215.0, "horizon_days": 42, "confidence": 0.6,
    }])
    row = ss.read_jsonl(path)[0]
    assert row["price_at_proposal"] == 204.0 and row["price_verified"] is True
