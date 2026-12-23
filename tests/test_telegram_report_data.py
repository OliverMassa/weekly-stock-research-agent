import traceback
from types import SimpleNamespace

import pytest
import requests

import data_fetcher
import telegram_bot as tg
from report import format_weekly_message


# ---------- Telegram ----------

def test_split_message_respects_limit_and_keeps_all_text():
    text = "\n".join(f"Zeile {i} " + "x" * 90 for i in range(200))
    chunks = tg.split_message(text, max_len=500)
    assert all(len(c) <= 500 for c in chunks) and len(chunks) > 1
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_split_message_handles_single_overlong_line():
    chunks = tg.split_message("a" * 1200, max_len=500)
    assert [len(c) for c in chunks] == [500, 500, 200]


def test_send_message_raises_on_http_error(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(tg.requests, "post", lambda *a, **k: SimpleNamespace(ok=False, status_code=401, text="Unauthorized"))
    with pytest.raises(RuntimeError, match="401"):
        tg.send_message("hi")


def test_get_new_messages_filters_commands_and_foreign_chats(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "111")
    updates = {"result": [
        {"update_id": 5, "message": {"text": "/help", "chat": {"id": 111}}},
        {"update_id": 6, "message": {"text": "AAPL gekauft", "chat": {"id": 111}, "date": 1}},
        {"update_id": 7, "message": {"text": "Spam von Fremden", "chat": {"id": 999}}},
        {"update_id": 8, "message": {"chat": {"id": 111}}},  # z.B. Foto ohne Text
    ]}
    fake = SimpleNamespace(ok=True, json=lambda: updates)
    monkeypatch.setattr(tg.requests, "get", lambda *a, **k: fake)

    messages, offset = tg.get_new_messages(4)
    assert [m["text"] for m in messages] == ["AAPL gekauft"]
    assert offset == 8  # auch ignorierte Updates zählen, sonst werden sie ewig neu geliefert


@pytest.mark.parametrize("call", [lambda: tg.send_message("hi"), lambda: tg.get_new_messages(0)])
def test_network_errors_do_not_leak_token(monkeypatch, call):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "GEHEIM")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")

    def boom(url, **k):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")

    monkeypatch.setattr(tg.requests, "post", boom)
    monkeypatch.setattr(tg.requests, "get", boom)
    with pytest.raises(RuntimeError) as exc:
        call()
    assert "GEHEIM" not in "".join(traceback.format_exception(exc.value))


def test_finnhub_error_does_not_leak_key(monkeypatch, caplog):
    monkeypatch.setenv("FINNHUB_API_KEY", "GEHEIM")

    def boom(url, params, timeout):
        raise requests.ConnectionError(f"{url}?token={params['token']}")

    monkeypatch.setattr(data_fetcher.requests, "get", boom)
    assert data_fetcher._finnhub_quote("AAPL") is None
    assert "nicht verfügbar" in caplog.text and "GEHEIM" not in caplog.text


# ---------- Bericht ----------

def test_report_contains_key_facts():
    buy = [{
        "symbol": "NVDA", "region": "US", "confidence": 0.62, "real_price": 200.0, "target_price": 214.0,
        "horizon_days": 42, "catalyst": "Earnings 26.8.", "reasoning": "Begründung", "key_risk": "Capex",
        "verified": True, "validation_note": "",
    }]
    reviews = [
        {"symbol": "MSFT", "recommendation": "hold", "confidence": 0.6, "recommended_remaining_days": 28, "reasoning": "ok"},
        {"symbol": "AAPL", "recommendation": "sell", "confidence": 0.7, "recommended_remaining_days": 0, "reasoning": "weg"},
    ]
    msg = format_weekly_message("Lage ruhig.", buy, reviews, rejected_count=2)
    for needle in ("NVDA", "62%", "+7.0%", "42 Tage", "HALTEN MSFT", "28 Tage", "VERKAUFEN AAPL", "2 Idee(n)"):
        assert needle in msg


def test_report_warns_about_unverified_price():
    buy = [{
        "symbol": "RHM.DE", "region": "DE", "confidence": 0.6, "believed_current_price": 1145.0,
        "target_price": 1200.0, "horizon_days": 42, "catalyst": "c", "reasoning": "r", "key_risk": "k", "verified": False,
    }]
    assert "nicht verifiziert" in format_weekly_message("", buy, [])


def test_report_without_ideas_says_so():
    assert "keine hinreichend überzeugende Kaufidee" in format_weekly_message("", [], [])


# ---------- Datenschicht ----------

def test_summarize_closes():
    closes = [100.0 + i for i in range(40)]  # steigt jeden Tag um 1
    s = data_fetcher.summarize_closes(closes)
    assert s["current_price"] == 139.0
    assert s["pct_change_5d"] == round((139 / 134 - 1) * 100, 1)
    assert s["pct_change_30d"] == round((139 / 109 - 1) * 100, 1)


def test_summarize_closes_needs_data():
    assert data_fetcher.summarize_closes([]) is None
    assert data_fetcher.summarize_closes([100.0]) is None
    assert data_fetcher.summarize_closes([None, 100.0]) is None


def test_market_data_falls_back_to_yfinance(monkeypatch):
    monkeypatch.setattr(data_fetcher, "_alpaca_history", lambda s: None)
    monkeypatch.setattr(data_fetcher, "_yfinance_history", lambda s: {"current_price": 10.0, "source": "yfinance"})
    monkeypatch.setattr(data_fetcher, "_finnhub_quote", lambda s: None)
    assert data_fetcher.get_market_data("AAPL", "US")["source"] == "yfinance"
    monkeypatch.setattr(data_fetcher, "_yfinance_history", lambda s: None)
    assert data_fetcher.get_market_data("AAPL", "US") is None


def test_news_skips_non_us_tickers():
    assert data_fetcher.fetch_recent_news(["RHM.DE", "SAP.DE"]) == []
