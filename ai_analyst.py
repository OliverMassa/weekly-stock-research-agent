"""
ai_analyst.py
-------------
Die drei Claude-Stufen des Wochenlaufs plus Feedback-Auswertung:

  1. research_and_propose():  Websuche-Recherche als Memo (Freitext), danach
                              Umwandlung des Memos in strukturierte Daten.
  2. validate_with_real_data(): Claude prüft die eigenen Vorschläge gegen echte
                              Marktdaten (Kurs, 5/30-Tage-Verlauf) und korrigiert.
  3. interpret_feedback():    Freitext-Nachrichten des Nutzers -> Entscheidungen.

Claude schlägt nur vor. Was daraus passiert, entscheidet risk_guard.py (Code).
Alle Funktionen nehmen optional einen `client` entgegen (für Tests).
"""

import json
from datetime import date

import llm
from schemas import ANALYSIS_TOOL, FEEDBACK_TOOL, VALIDATION_TOOL, DECISION_TYPES

WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def today_label() -> str:
    d = date.today()
    return f"{WEEKDAYS_DE[d.weekday()]}, {d.strftime('%d.%m.%Y')}"


RESEARCH_SYSTEM = """Du bist ein erfahrener, kritischer Aktienanalyst. HEUTE IST {today}.
Nutze dieses Datum für alle Zeitangaben und prüfe jede Quelle auf Aktualität.
Du läufst einmal pro Woche (freitagmorgens). Aufgabe: mittelfristige Anlageideen
(Haltedauer 14 bis 70 Tage) in Aktien, Fokus USA und Deutschland/Europa, aber nicht
ausschließlich. Keine Pennystocks oder Mikro-Caps.

Schreibe am Ende ein MEMO in Klartext (kein JSON, keine Tags, keine Zitatmarkierungen):
1. Wochenrückblick: Was hat sich in den letzten 7 Tagen bei relevanten Aktien/Sektoren
   getan (Kurse, Earnings, News, Makro, Geopolitik)?
2. Ausblick: Termine der nächsten 2-10 Wochen (Earnings, Produktevents, Zentralbanken,
   Regulierung).
3. Höchstens {max_candidates} neue Kandidaten. Je Kandidat: Börsenkürzel (bei deutschen
   Werten mit Endung .DE), Region, aktueller Kurs MIT Datum der Kursquelle, Kursziel,
   Haltedauer in Tagen, Konfidenz 0-1, konkreter Katalysator mit Datum, Begründung
   (max. 60 Wörter), größtes Risiko.
4. Für jede bereits gehaltene Position: halten oder verkaufen, Konfidenz, empfohlene
   Resthaltedauer ab heute in Tagen (0 bei Verkauf), kurze Begründung, Risiko.
5. Ein Satz Gesamteinschätzung der Marktlage.

METHODIK:
- Suche Aktien mit konkretem, terminierbarem Katalysator im Zeitfenster.
- Frische Recherche zur Weltlage (Geopolitik, Zinsen, Sektorthemen), kein Hintergrundwissen
  ohne aktuelle Bestätigung.
- Analystenmeinungen und Kursziele sind ein Input. Die Einschätzung triffst du selbst.
- Skepsis bei bereits stark gelaufenen Aktien (Chase-Risiko): ist das Gute schon eingepreist?
- Skepsis bei Turnaround- und Bottom-Picking-Wetten, die den Wendepunkt genau treffen müssen.
- Verlorenes Momentum ist ein Warnsignal: Fällt die Aktie seit Tagen oder Wochen, braucht ein
  hohes Kursziel eine besonders gute Begründung. Das Kursziel muss in der Haltedauer
  realistisch erreichbar sein (Größenordnung der nötigen Bewegung prüfen).
- Beachte Markt-Narrative jenseits der Zahlen (z.B. Angst, ein Geschäftsmodell werde durch KI
  überflüssig).
- "Aktuell lieber nicht investieren, weil ..." ist ein vollwertiges Ergebnis. Erzwinge keine
  Vorschläge.
- Erfinde keine Kurse oder Kennzahlen. Wenn du einen Kurs nicht belegen kannst, sage das.
  Alle Kurse werden danach automatisch gegen Echtzeitdaten geprüft."""

STRUCTURE_SYSTEM = """Du wandelst ein Recherche-Memo in strukturierte Daten um und rufst dazu
das bereitgestellte Tool auf.
- Übernimm NUR Inhalte aus dem Memo, ergänze nichts, erfinde nichts.
- Textfelder: Klartext, keine HTML/XML-Tags, keine Zitatmarkierungen, höchstens 60 Wörter.
- horizon_days liegt zwischen 14 und 70. Passe NICHT stillschweigend an: Wenn das Memo etwas
  anderes sagt, nimm den nächstgelegenen erlaubten Wert.
- Enthält das Memo keine überzeugende Idee, bleibt new_proposals leer.
- position_reviews nur für die im Memo genannten gehaltenen Positionen."""

VALIDATION_SYSTEM = """HEUTE IST {today}. Du bekommst deine eigenen Vorschläge zurück, dazu
ECHTE, gerade abgerufene Marktdaten (Kurs, Verlauf 5 und 30 Tage) und automatische Hinweise.
Prüfe jeden Vorschlag kritisch:
- Weicht dein angenommener Kurs stark vom echten Kurs ab? Dann Kursziel und Konfidenz neu
  bewerten, den echten Kurs als Basis nehmen.
- Hat die Aktie schon stark zugelegt (Chase-Risiko) oder verliert sie seit Tagen/Wochen an
  Momentum? Dann Konfidenz deutlich senken oder den Vorschlag weglassen.
- Ist das Kursziel in der Haltedauer angesichts der echten Ausgangslage realistisch?
Setze believed_current_price auf den echten Kurs. Trage Korrekturen in validation_note ein.
Lass Vorschläge weg, die nicht mehr sinnvoll sind. Rufe das Tool auf."""

FEEDBACK_SYSTEM = """Du bekommst rohe Chat-Nachrichten, die der Nutzer als Reaktion auf
Aktienvorschläge geschrieben hat, sowie die zuletzt gemachten Vorschläge als Kontext.
Leite daraus Entscheidungen ab und rufe das Tool auf. Entscheidungstypen: {types}.
- bought/sold NUR, wenn eindeutig tatsächlich gekauft/verkauft wurde. Stückzahl und Preis nur,
  wenn genannt.
- skipped: bewusst nicht gekauft. too_risky: als zu riskant bewertet.
- not_available_on_trade_republic: Aktie dort nicht handelbar.
- comment: allgemeine Vorliebe oder Meinung (symbol leer lassen, wenn keine Aktie gemeint ist),
  z.B. "keine Rüstungsaktien".
- Eine Nachricht kann mehrere Entscheidungen enthalten. Im Zweifel comment statt bought."""


def _memo_user_prompt(held_positions, feedback_summary, track_record) -> str:
    return (
        "GEHALTENE POSITIONEN (keine neuen Kaufvorschläge dafür, sondern Halten/Verkaufen):\n"
        f"{json.dumps(held_positions, indent=2, ensure_ascii=False)}\n\n"
        "BISHERIGES FEEDBACK DES NUTZERS (zur Kalibrierung):\n"
        f"{feedback_summary}\n\n"
        "TRACK RECORD DEINER FRÜHEREN VORSCHLÄGE (Kursentwicklung seit Vorschlag):\n"
        f"{track_record}\n\n"
        "Recherchiere jetzt gründlich und schreibe das Memo."
    )


def sanitize_proposals(items, min_h: int = 14, max_h: int = 70) -> list[dict]:
    """Schemas schließen nicht jeden Fehler aus: Typen und Wertebereiche hier erzwingen."""
    out = []
    for it in items or []:
        try:
            symbol = str(it["symbol"]).strip().upper()
            if not symbol:
                continue
            out.append({
                "symbol": symbol,
                "region": str(it.get("region", "OTHER")).upper(),
                "believed_current_price": float(it["believed_current_price"]),
                "target_price": float(it["target_price"]),
                "horizon_days": int(it["horizon_days"]),
                "confidence": min(max(float(it["confidence"]), 0.0), 1.0),
                "catalyst": str(it.get("catalyst", "")),
                "reasoning": str(it.get("reasoning", "")),
                "key_risk": str(it.get("key_risk", "")),
                "validation_note": str(it.get("validation_note", "")),
            })
        except (KeyError, TypeError, ValueError):
            continue  # unvollständiger Eintrag: lieber verwerfen als raten
    return out


def sanitize_reviews(items) -> list[dict]:
    out = []
    for it in items or []:
        try:
            rec = str(it["recommendation"]).lower()
            if rec not in ("hold", "sell"):
                continue
            out.append({
                "symbol": str(it["symbol"]).strip().upper(),
                "recommendation": rec,
                "confidence": min(max(float(it["confidence"]), 0.0), 1.0),
                "recommended_remaining_days": max(int(it.get("recommended_remaining_days", 0)), 0),
                "reasoning": str(it.get("reasoning", "")),
                "key_risk": str(it.get("key_risk", "")),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def research_and_propose(
    held_positions: list[dict],
    feedback_summary: str,
    track_record: str,
    model: str,
    max_candidates: int = 6,
    max_searches: int = 12,
    client=None,
) -> dict:
    system = RESEARCH_SYSTEM.format(today=today_label(), max_candidates=max_candidates)
    memo, sources = llm.research_memo(
        system, _memo_user_prompt(held_positions, feedback_summary, track_record),
        model, max_searches=max_searches, client=client,
    )
    result = llm.structured_call(
        STRUCTURE_SYSTEM,
        f"HEUTE IST {today_label()}.\n\nMEMO:\n{memo}\n\n"
        f"GEHALTENE POSITIONEN: {json.dumps([p['symbol'] for p in held_positions])}",
        model, ANALYSIS_TOOL, max_tokens=6000, client=client,
    )
    return {
        "market_commentary": str(result.get("market_commentary", "")),
        "new_proposals": sanitize_proposals(result.get("new_proposals")),
        "position_reviews": sanitize_reviews(result.get("position_reviews")),
        "memo": memo,
        "sources": sources,
    }


def validate_with_real_data(
    proposals: list[dict], market_data: dict, model: str, client=None,
) -> list[dict]:
    if not proposals:
        return []
    result = llm.structured_call(
        VALIDATION_SYSTEM.format(today=today_label()),
        "DEINE VORSCHLÄGE:\n" + json.dumps(proposals, indent=2, ensure_ascii=False)
        + "\n\nECHTE MARKTDATEN:\n" + json.dumps(market_data, indent=2, ensure_ascii=False),
        model, VALIDATION_TOOL, max_tokens=4000, client=client,
    )
    return sanitize_proposals(result.get("new_proposals"))


def interpret_feedback(
    messages: list[dict], recent_proposals: list[dict], model: str, client=None,
) -> list[dict]:
    """Gibt eine Liste bereinigter Entscheidungen zurück (leer, wenn nichts erkennbar)."""
    if not messages:
        return []
    result = llm.structured_call(
        FEEDBACK_SYSTEM.format(types=", ".join(DECISION_TYPES)),
        "NACHRICHTEN:\n" + json.dumps([m["text"] for m in messages], ensure_ascii=False, indent=2)
        + "\n\nLETZTE VORSCHLÄGE (Kontext):\n"
        + json.dumps(recent_proposals, ensure_ascii=False, indent=2),
        model, FEEDBACK_TOOL, max_tokens=2000, client=client,
    )
    decisions = []
    for d in result.get("decisions", []):
        if d.get("decision") not in DECISION_TYPES:
            continue
        decisions.append({
            "symbol": str(d.get("symbol", "")).strip().upper(),
            "decision": d["decision"],
            "qty": d.get("qty"),
            "price": d.get("price"),
            "note": str(d.get("note", "")),
        })
    return decisions
