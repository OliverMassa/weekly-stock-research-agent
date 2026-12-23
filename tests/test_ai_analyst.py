import ai_analyst
from conftest import FakeClient, response, text_block, tool_block


def _proposal(**over):
    base = {
        "symbol": "nvda", "region": "US", "believed_current_price": 200, "target_price": 215,
        "horizon_days": 42, "confidence": 0.6, "catalyst": "Earnings", "reasoning": "r", "key_risk": "k",
    }
    base.update(over)
    return base


def test_sanitize_proposals_normalizes_and_drops_broken_items():
    items = [_proposal(confidence=1.7), {"symbol": "X"}, _proposal(symbol="  ", horizon_days=30), _proposal(symbol="sap.de")]
    out = ai_analyst.sanitize_proposals(items)
    assert [p["symbol"] for p in out] == ["NVDA", "SAP.DE"]
    assert out[0]["confidence"] == 1.0  # auf 0..1 begrenzt


def test_sanitize_reviews_rejects_unknown_recommendation():
    items = [
        {"symbol": "msft", "recommendation": "hold", "confidence": 0.6, "recommended_remaining_days": 20,
         "reasoning": "r", "key_risk": "k"},
        {"symbol": "aapl", "recommendation": "buy_more", "confidence": 0.6},
    ]
    out = ai_analyst.sanitize_reviews(items)
    assert len(out) == 1 and out[0]["symbol"] == "MSFT"


def test_research_and_propose_two_step_flow():
    analysis = {
        "market_commentary": "Nervöser Markt.",
        "new_proposals": [_proposal()],
        "position_reviews": [{
            "symbol": "msft", "recommendation": "hold", "confidence": 0.6,
            "recommended_remaining_days": 30, "reasoning": "r", "key_risk": "k",
        }],
    }
    client = FakeClient([
        response([text_block("MEMO: NVDA ist spannend. ", urls=["https://q.example"])]),
        response([tool_block("submit_analysis", analysis)], "tool_use"),
    ])
    result = ai_analyst.research_and_propose(
        [{"symbol": "MSFT", "source": "real"}], "kein Feedback", "kein Track Record", "m", client=client,
    )
    assert result["new_proposals"][0]["symbol"] == "NVDA"
    assert result["position_reviews"][0]["symbol"] == "MSFT"
    assert result["sources"] == [{"url": "https://q.example", "title": "T https://q.example"}]
    # Schritt 1 nutzt die Websuche, Schritt 2 erzwingt das Tool und hat keine Websuche
    assert client.calls[0]["tools"][0]["name"] == "web_search"
    assert client.calls[1]["tool_choice"]["name"] == "submit_analysis"
    # Heutiges Datum steht im Prompt (früher hat das Modell das Datum geraten)
    assert "HEUTE IST" in client.calls[0]["system"]


def test_validate_with_real_data_skips_call_when_nothing_to_check():
    client = FakeClient([])
    assert ai_analyst.validate_with_real_data([], {}, "m", client=client) == []
    assert client.calls == []


def test_interpret_feedback_filters_invalid_decisions():
    payload = {"decisions": [
        {"symbol": "aapl", "decision": "bought", "qty": 5, "price": 210, "note": "gekauft"},
        {"symbol": "tsm", "decision": "weird_value", "note": "?"},
        {"symbol": "", "decision": "comment", "note": "keine Rüstung"},
    ]}
    client = FakeClient([response([tool_block("submit_feedback_interpretation", payload)], "tool_use")])
    out = ai_analyst.interpret_feedback([{"text": "AAPL gekauft"}], [], "m", client=client)
    assert [d["decision"] for d in out] == ["bought", "comment"]
    assert out[0]["symbol"] == "AAPL"


def test_interpret_feedback_without_messages_makes_no_call():
    client = FakeClient([])
    assert ai_analyst.interpret_feedback([], [], "m", client=client) == []
    assert client.calls == []
