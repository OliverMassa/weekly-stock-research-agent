"""
schemas.py
----------
JSON-Schemas für die strukturierten Claude-Antworten (Tool-Use).

Hintergrund: Wenn man ein Sprachmodell bittet, "nur JSON" als Text zu
schreiben, bricht das Parsen sporadisch, z.B. wegen unescapter Anführungs-
zeichen in Freitextfeldern oder wegen Zitat-Markup aus der Websuche. Mit
erzwungenem Tool-Aufruf (tool_choice) liefert die API die Felder bereits
als geparstes Objekt. Der Code prüft die Werte danach zusätzlich selbst
(siehe ai_analyst.sanitize_*), weil Schemas nicht jeden Fehler ausschließen.
"""

_PROPOSAL_PROPERTIES = {
    "symbol": {"type": "string", "description": "Börsenkürzel, z.B. NVDA oder RHM.DE"},
    "region": {"type": "string", "enum": ["US", "DE", "EU", "OTHER"]},
    "believed_current_price": {"type": "number", "description": "Aktueller Kurs laut Recherche"},
    "target_price": {"type": "number"},
    "horizon_days": {"type": "integer", "description": "Geplante Haltedauer in Tagen (14-70)"},
    "confidence": {"type": "number", "description": "0.0 bis 1.0"},
    "catalyst": {"type": "string", "description": "Konkreter Katalysator mit Datum"},
    "reasoning": {"type": "string", "description": "Max. 60 Wörter, Klartext ohne Tags"},
    "key_risk": {"type": "string", "description": "Größter Gegenfaktor, Klartext"},
}
_PROPOSAL_REQUIRED = [
    "symbol", "region", "believed_current_price", "target_price",
    "horizon_days", "confidence", "catalyst", "reasoning", "key_risk",
]

PROPOSAL_ITEM = {
    "type": "object",
    "properties": _PROPOSAL_PROPERTIES,
    "required": _PROPOSAL_REQUIRED,
}

POSITION_REVIEW_ITEM = {
    "type": "object",
    "properties": {
        "symbol": {"type": "string"},
        "recommendation": {"type": "string", "enum": ["hold", "sell"]},
        "confidence": {"type": "number"},
        "recommended_remaining_days": {
            "type": "integer",
            "description": "Empfohlene Resthaltedauer ab heute in Tagen, 0 bei sofortigem Verkauf",
        },
        "reasoning": {"type": "string", "description": "Max. 60 Wörter, Klartext ohne Tags"},
        "key_risk": {"type": "string"},
    },
    "required": ["symbol", "recommendation", "confidence", "recommended_remaining_days", "reasoning", "key_risk"],
}

ANALYSIS_TOOL = {
    "name": "submit_analysis",
    "description": "Reicht die fertige Wochenanalyse ein.",
    "input_schema": {
        "type": "object",
        "properties": {
            "market_commentary": {"type": "string", "description": "1-3 Sätze Gesamtlage, Klartext"},
            "new_proposals": {"type": "array", "items": PROPOSAL_ITEM},
            "position_reviews": {"type": "array", "items": POSITION_REVIEW_ITEM},
        },
        "required": ["market_commentary", "new_proposals", "position_reviews"],
    },
}

_VALIDATED_ITEM = {
    "type": "object",
    "properties": {
        **_PROPOSAL_PROPERTIES,
        "validation_note": {"type": "string", "description": "Was wurde warum korrigiert? Leer, wenn nichts."},
    },
    "required": _PROPOSAL_REQUIRED,
}

VALIDATION_TOOL = {
    "name": "submit_validated_proposals",
    "description": "Reicht die gegen Marktdaten geprüften Vorschläge ein (nicht mehr sinnvolle weglassen).",
    "input_schema": {
        "type": "object",
        "properties": {"new_proposals": {"type": "array", "items": _VALIDATED_ITEM}},
        "required": ["new_proposals"],
    },
}

DECISION_TYPES = [
    "bought", "sold", "skipped", "too_risky", "not_available_on_trade_republic", "comment",
]

FEEDBACK_TOOL = {
    "name": "submit_feedback_interpretation",
    "description": "Reicht die aus den Nutzernachrichten abgeleiteten Entscheidungen ein.",
    "input_schema": {
        "type": "object",
        "properties": {
            "decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string", "description": "Börsenkürzel; leer bei allgemeinem Kommentar"},
                        "decision": {"type": "string", "enum": DECISION_TYPES},
                        "qty": {"type": "number", "description": "Stückzahl, nur bei bought/sold, falls genannt"},
                        "price": {"type": "number", "description": "Preis, nur falls genannt"},
                        "note": {"type": "string", "description": "Begründung/Kontext in Nutzerwörtern, kurz"},
                    },
                    "required": ["symbol", "decision", "note"],
                },
            }
        },
        "required": ["decisions"],
    },
}
