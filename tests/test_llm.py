import pytest

import llm
from conftest import FakeClient, response, text_block, tool_block

TOOL = {"name": "submit_x", "description": "d", "input_schema": {"type": "object"}}


def test_structured_call_returns_clean_tool_input():
    # Genau der Fehlerfall aus dem Alltag: Zitat-Markup und Anführungszeichen im Text
    payload = {"reasoning": '<cite index="1-2">Software unter Druck („vibe coding")</cite> bleibt Risiko.'}
    client = FakeClient([response([tool_block("submit_x", payload)], "tool_use")])
    result = llm.structured_call("sys", "user", "m", TOOL, client=client)
    assert result["reasoning"] == 'Software unter Druck („vibe coding") bleibt Risiko.'
    sent = client.calls[0]
    assert sent["tool_choice"] == {"type": "tool", "name": "submit_x"}


def test_structured_call_raises_when_truncated():
    client = FakeClient([response([tool_block("submit_x", {})], "max_tokens")])
    with pytest.raises(llm.LLMError):
        llm.structured_call("s", "u", "m", TOOL, client=client)


def test_structured_call_raises_without_tool_use():
    client = FakeClient([response([text_block("Ich antworte lieber frei.")])])
    with pytest.raises(llm.LLMError):
        llm.structured_call("s", "u", "m", TOOL, client=client)


def test_research_memo_collects_sources_and_strips_markup():
    client = FakeClient([response([
        text_block('Rheinmetall <cite index="3-1">meldete Rekord</cite>. ', urls=["https://a.example"]),
        text_block("Zweiter Absatz.", urls=["https://a.example", "https://b.example"]),
    ])])
    memo, sources = llm.research_memo("s", "u", "m", client=client)
    assert "<cite" not in memo and "Rekord" in memo
    assert {s["url"] for s in sources} == {"https://a.example", "https://b.example"}
    assert client.calls[0]["tools"][0]["max_uses"] == 12


def test_research_memo_continues_after_pause_turn():
    client = FakeClient([
        response([text_block("Teil 1. ")], "pause_turn"),
        response([text_block("Teil 2.")], "end_turn"),
    ])
    memo, _ = llm.research_memo("s", "u", "m", client=client)
    assert memo == "Teil 1. Teil 2."
    assert len(client.calls) == 2
    assert client.calls[1]["messages"][-1]["role"] == "assistant"


def test_research_memo_raises_when_truncated():
    client = FakeClient([response([text_block("abgeschnitt")], "max_tokens")])
    with pytest.raises(llm.LLMError):
        llm.research_memo("s", "u", "m", client=client)


def test_research_memo_gives_up_after_too_many_pauses():
    client = FakeClient([response([text_block("x")], "pause_turn") for _ in range(10)])
    with pytest.raises(llm.LLMError):
        llm.research_memo("s", "u", "m", max_continuations=2, client=client)
