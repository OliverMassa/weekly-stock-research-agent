import risk_guard as rg


def _p(**over):
    base = {
        "symbol": "XYZ", "region": "US", "believed_current_price": 100.0, "target_price": 106.0,
        "horizon_days": 28, "confidence": 0.7, "catalyst": "c", "reasoning": "r", "key_risk": "k",
    }
    base.update(over)
    return base


GOOD_MARKET = {"current_price": 100.0, "pct_change_5d": 1.0, "pct_change_30d": 4.0}


def test_realistic_proposal_is_accepted(config):
    accepted, rejected = rg.apply_realism_checks([_p()], {"XYZ": GOOD_MARKET}, config)
    assert len(accepted) == 1 and not rejected
    assert accepted[0]["verified"] is True and accepted[0]["real_price"] == 100.0


def test_amd_case_is_rejected(config):
    """Kursziel 730 bei Kurs 500, 14 Tage Haltedauer, Momentum verloren."""
    amd = _p(symbol="AMD", believed_current_price=500, target_price=730, horizon_days=14)
    market = {"AMD": {"current_price": 500.0, "pct_change_5d": -6.0, "pct_change_30d": -18.0}}
    accepted, rejected = rg.apply_realism_checks([amd], market, config)
    assert not accepted
    reasons = " ".join(rejected[0]["reject_reasons"])
    assert "unrealistisch" in reasons and "Momentum verloren" in reasons


def test_stale_price_assumption_is_rejected(config):
    p = _p(believed_current_price=100, target_price=108)
    market = {"XYZ": {"current_price": 140.0, "pct_change_5d": 0.0, "pct_change_30d": 0.0}}
    _, rejected = rg.apply_realism_checks([p], market, config)
    assert "weicht" in rejected[0]["reject_reasons"][0]


def test_target_cap_scales_with_horizon(config):
    # 14 Tage: höchstens +8%; 70 Tage: höchstens +30% (absolute Obergrenze)
    short = _p(horizon_days=14, target_price=110)
    long_ok = _p(symbol="L", horizon_days=70, target_price=125)
    long_bad = _p(symbol="B", horizon_days=70, target_price=135)
    market = {s: GOOD_MARKET for s in ("XYZ", "L", "B")}
    accepted, rejected = rg.apply_realism_checks([short, long_ok, long_bad], market, config)
    assert [a["symbol"] for a in accepted] == ["L"]
    assert {r["symbol"] for r in rejected} == {"XYZ", "B"}


def test_target_below_price_is_rejected(config):
    _, rejected = rg.apply_realism_checks([_p(target_price=95)], {"XYZ": GOOD_MARKET}, config)
    assert "nicht über" in rejected[0]["reject_reasons"][0]


def test_horizon_outside_window_is_rejected(config):
    for days in (7, 120):
        _, rejected = rg.apply_realism_checks([_p(horizon_days=days)], {"XYZ": GOOD_MARKET}, config)
        assert rejected and "Haltedauer" in rejected[0]["reject_reasons"][0]


def test_penny_stock_is_rejected(config):
    p = _p(believed_current_price=2.0, target_price=2.1)
    market = {"XYZ": {"current_price": 2.0, "pct_change_5d": 0, "pct_change_30d": 0}}
    _, rejected = rg.apply_realism_checks([p], market, config)
    assert "Mindestpreis" in " ".join(rejected[0]["reject_reasons"])


def test_unverified_proposal_is_kept_but_flagged(config):
    accepted, _ = rg.apply_realism_checks([_p(region="DE")], {"XYZ": None}, config)
    assert accepted[0]["verified"] is False and "Kurs nicht verifiziert" in accepted[0]["flags"]


def test_paper_only_trades_verified_us_tickers(config):
    props = [
        {**_p(symbol="A"), "verified": True}, {**_p(symbol="B"), "verified": False},
        {**_p(symbol="C", region="DE"), "verified": True}, {**_p(symbol="D"), "verified": True},
    ]
    out = rg.filter_for_paper_execution(props, config, held_paper={"D"})
    assert [p["symbol"] for p in out] == ["A"]


def test_paper_order_limit(config):
    props = [{**_p(symbol=f"S{i}"), "verified": True} for i in range(10)]
    assert len(rg.filter_for_paper_execution(props, config, set())) == config["risk"]["max_new_orders_per_run"]


def test_notification_filters_and_ranks(config):
    props = [
        {**_p(symbol="LOW", confidence=0.3), "verified": True},
        {**_p(symbol="HELD", confidence=0.9), "verified": True},
        {**_p(symbol="NOTTR", confidence=0.9), "verified": True},
        {**_p(symbol="MID", confidence=0.6), "verified": True},
        {**_p(symbol="TOP", confidence=0.8, region="DE"), "verified": False},
    ]
    out = rg.filter_for_notification(props, config, held_real={"HELD"}, tr_excludes={"NOTTR"})
    assert [p["symbol"] for p in out] == ["TOP", "MID"]


def test_notification_can_require_verified_prices(config):
    config["notification"]["allow_unverified"] = False
    props = [{**_p(symbol="U", confidence=0.9), "verified": False}]
    assert rg.filter_for_notification(props, config, set(), set()) == []


def test_position_size_respects_max_pct(config):
    account = type("A", (), {"equity": "100000"})()
    assert rg.calc_position_size(account, 200.0, config) == 50  # 10% von 100k / 200
    assert rg.calc_position_size(account, 0, config) == 0


def test_kill_switch(tmp_path):
    assert rg.check_kill_switch(str(tmp_path)) is False
    (tmp_path / "STOP").write_text("")
    assert rg.check_kill_switch(str(tmp_path)) is True


def test_daily_loss_limit(config):
    ok = type("A", (), {"equity": "99000", "last_equity": "100000"})()
    bad = type("A", (), {"equity": "96000", "last_equity": "100000"})()
    assert rg.check_daily_loss_limit(ok, config) is False
    assert rg.check_daily_loss_limit(bad, config) is True


def test_paper_execution_respects_confidence_and_prefers_highest(config):
    config["paper_trading"]["min_confidence"] = 0.55
    config["risk"]["max_new_orders_per_run"] = 2
    ideas = [
        {"symbol": s, "region": "US", "verified": True, "confidence": c}
        for s, c in (("LOW", 0.54), ("OK", 0.55), ("MID", 0.6), ("TOP", 0.8))
    ]
    assert [p["symbol"] for p in rg.filter_for_paper_execution(ideas, config, set())] == ["TOP", "MID"]
