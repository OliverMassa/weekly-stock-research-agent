"""
risk_guard.py
-------------
Deterministische Regeln in reinem Python, ohne LLM. Hier wird entschieden, was
Claudes Vorschläge werden dürfen. Alle Schwellen stehen in config.yaml.

Zwei Schichten:
  assess_proposal()      Realitätscheck eines Vorschlags gegen echte Marktdaten
                         (Kursabweichung, Kursziel-Realismus, Momentum, Haltedauer).
  filter_for_*()         Auswahl für Paper-Ausführung bzw. Telegram.

Auslöser für den Realitätscheck war ein Fall mit Kursziel 730 bei Kurs 500, 14 Tage
Haltedauer und verlorenem Momentum. Ein solcher Vorschlag scheitert hier hart.
"""

import os


def check_kill_switch(base_dir: str = ".") -> bool:
    """Existiert eine Datei namens STOP, wird nichts ausgeführt."""
    return os.path.exists(os.path.join(base_dir, "STOP"))


def check_daily_loss_limit(account, config: dict) -> bool:
    """True = Verlustlimit des Paper-Kontos überschritten."""
    last = float(account.last_equity)
    if last == 0:
        return False
    change = (float(account.equity) - last) / last
    return change <= -config["risk"]["max_daily_loss_pct"]


def assess_proposal(p: dict, market: dict | None, config: dict) -> dict:
    """
    Gibt {"hard": [...], "flags": [...], "verified": bool, "real_price": float|None}.
    hard   = Ausschlussgründe, der Vorschlag wird verworfen.
    flags  = Hinweise, der Vorschlag bleibt (z.B. Kurs nicht verifizierbar).
    """
    research, val = config["research"], config["validation"]
    hard, flags = [], []

    horizon = p.get("horizon_days")
    if horizon is None or not (research["min_horizon_days"] <= horizon <= research["max_horizon_days"]):
        hard.append(
            f"Haltedauer {horizon} Tage außerhalb {research['min_horizon_days']}-{research['max_horizon_days']}"
        )

    real_price = None
    verified = bool(market and market.get("current_price"))
    if not verified:
        flags.append("Kurs nicht verifiziert")
        price_for_checks = p.get("believed_current_price") or 0
    else:
        real_price = float(market["current_price"])
        price_for_checks = real_price

        believed = p.get("believed_current_price") or 0
        if believed > 0:
            deviation = abs(believed / real_price - 1) * 100
            if deviation > val["max_price_deviation_pct"]:
                hard.append(f"Angenommener Kurs {believed} weicht {deviation:.0f}% vom echten Kurs {real_price} ab")

        c30, c5 = market.get("pct_change_30d"), market.get("pct_change_5d")
        if c30 is not None and c30 < val["min_pct_change_30d"]:
            hard.append(f"Momentum verloren: {c30}% in 30 Tagen")
        if c5 is not None and c5 < val["min_pct_change_5d"]:
            hard.append(f"Momentum verloren: {c5}% in 5 Tagen")

    if price_for_checks and price_for_checks < research["min_price"]:
        hard.append(f"Kurs {price_for_checks} unter Mindestpreis {research['min_price']}")

    target = p.get("target_price") or 0
    if price_for_checks > 0 and target > 0 and horizon:
        upside = (target / price_for_checks - 1) * 100
        allowed = min(val["max_target_upside_pct"], val["max_weekly_upside_pct"] * horizon / 7)
        if upside <= 0:
            hard.append("Kursziel liegt nicht über dem aktuellen Kurs")
        elif upside > allowed:
            hard.append(f"Kursziel +{upside:.0f}% in {horizon} Tagen unrealistisch (erlaubt bis +{allowed:.0f}%)")

    return {"hard": hard, "flags": flags, "verified": verified, "real_price": real_price}


def apply_realism_checks(proposals: list[dict], market_data: dict, config: dict) -> tuple[list[dict], list[dict]]:
    """Teilt in (akzeptiert, verworfen). Akzeptierte tragen verified/flags/real_price."""
    accepted, rejected = [], []
    for p in proposals:
        a = assess_proposal(p, market_data.get(p["symbol"]), config)
        if a["hard"]:
            rejected.append({**p, "reject_reasons": a["hard"]})
        else:
            accepted.append({**p, "verified": a["verified"], "flags": a["flags"], "real_price": a["real_price"]})
    return accepted, rejected


def filter_for_paper_execution(proposals: list[dict], config: dict, held_paper: set[str]) -> list[dict]:
    """
    Nur verifizierte US-Ticker ab Mindestkonfidenz, die nicht schon gehalten werden, höchste Konfidenz
    zuerst. Nie auf unverifizierter Basis handeln.
    """
    min_confidence = config["paper_trading"]["min_confidence"]
    limit = config["risk"]["max_new_orders_per_run"]
    out = []
    for p in sorted(proposals, key=lambda x: x["confidence"], reverse=True):
        if p["confidence"] < min_confidence:
            continue
        if p["symbol"] in held_paper or p.get("region") != "US" or not p.get("verified"):
            continue
        out.append(p)
        if len(out) >= limit:
            break
    return out


def filter_for_notification(
    proposals: list[dict], config: dict, held_real: set[str], tr_excludes: set[str],
) -> list[dict]:
    """Ideen fürs echte Konto (alle Regionen). Auswahl nach Konfidenz, höchste zuerst."""
    n = config["notification"]
    out = []
    for p in sorted(proposals, key=lambda x: x["confidence"], reverse=True):
        if p["symbol"] in held_real or p["symbol"] in tr_excludes:
            continue
        if p["confidence"] < n["min_confidence"]:
            continue
        if not p.get("verified") and not n["allow_unverified"]:
            continue
        out.append(p)
        if len(out) >= n["max_per_run"]:
            break
    return out


def calc_position_size(account, price: float, config: dict) -> int:
    """Stückzahl: höchstens max_position_pct des Kontowerts pro Position."""
    if price <= 0:
        return 0
    return max(int(float(account.equity) * config["risk"]["max_position_pct"] // price), 0)
