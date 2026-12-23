"""
report.py
---------
Baut die Telegram-Nachricht des Wochenlaufs (reine Textformatierung, gut testbar).
"""


def _sign(x) -> str:
    return "?" if x is None else f"{x:+.1f}%"


def format_weekly_message(
    commentary: str,
    buy_ideas: list[dict],
    reviews: list[dict],
    rejected_count: int = 0,
    review_hold: bool = True,
    low_confidence_count: int = 0,
) -> str:
    parts = ["📅 Wochenanalyse"]
    if commentary:
        parts.append(f"🧭 {commentary}")

    for p in buy_ideas:
        price = p.get("real_price") or p.get("believed_current_price")
        upside = (p["target_price"] / price - 1) * 100 if price else None
        note = "" if p.get("verified") else "\n⚠️ Kurs nicht verifiziert, bitte selbst prüfen."
        flags = f"\nKorrektur: {p['validation_note']}" if p.get("validation_note") else ""
        parts.append(
            f"🟢 {p['symbol']} ({p.get('region', '?')}) | Konfidenz {p['confidence']:.0%}\n"
            f"Kurs {price} → Ziel {p['target_price']} ({_sign(upside)}) | Haltedauer ca. {p['horizon_days']} Tage\n"
            f"Katalysator: {p['catalyst']}\n{p['reasoning']}\nRisiko: {p['key_risk']}{flags}{note}"
        )

    for r in reviews:
        if r["recommendation"] == "sell":
            parts.append(f"🔴 VERKAUFEN {r['symbol']} | Konfidenz {r['confidence']:.0%}\n{r['reasoning']}")
        elif review_hold:
            parts.append(
                f"🟡 HALTEN {r['symbol']} | Konfidenz {r['confidence']:.0%} | "
                f"noch ca. {r['recommended_remaining_days']} Tage\n{r['reasoning']}"
            )

    if not buy_ideas and not any(r["recommendation"] == "sell" for r in reviews):
        parts.append("Diese Woche keine hinreichend überzeugende Kaufidee.")
    if rejected_count:
        parts.append(f"ℹ️ {rejected_count} Idee(n) wurden von den Plausibilitätsregeln verworfen (Details im Log).")

    if low_confidence_count:
        parts.append(f"ℹ️ {low_confidence_count} Idee(n) lagen unter der Mindestkonfidenz (Details im Log).")

    parts.append(
        "💬 Antworte in normaler Sprache, z.B. „AAPL gekauft, 5 Stück zu 210“ oder „TSMC zu riskant“. "
        "Dein Feedback fließt in die nächste Analyse ein."
    )
    return "\n\n".join(parts)
