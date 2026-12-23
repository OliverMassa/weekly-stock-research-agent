"""
data_fetcher.py
---------------
Echte Marktdaten als Gegengewicht zu dem, was Claude per Websuche "glaubt":

  - US-Ticker:     Alpaca (IEX-Feed, im Free-Tier verfügbar)
  - Europa/andere: yfinance (inoffizielle Yahoo-Schnittstelle, kein API-Key)
  - Fallback:      Finnhub-Quote (optional, im Free-Tier nur US-Aktien)

Jede Funktion gibt bei Fehlern None bzw. leere Strukturen zurück statt
abzustürzen. Fehlende Daten werden später im Risk-Guard als "nicht verifiziert"
behandelt, nicht stillschweigend akzeptiert.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

import requests

log = logging.getLogger(__name__)
FINNHUB_URL = "https://finnhub.io/api/v1"


def summarize_closes(closes: list[float]) -> dict | None:
    """Kurs + 5/30-Tage-Veränderung aus einer Liste von Tagesschlusskursen (alt -> neu)."""
    closes = [float(c) for c in closes if c is not None]
    if len(closes) < 2:
        return None
    last = closes[-1]
    ref5 = closes[-6] if len(closes) >= 6 else closes[0]
    ref30 = closes[-31] if len(closes) >= 31 else closes[0]
    return {
        "current_price": round(last, 2),
        "pct_change_5d": round((last / ref5 - 1) * 100, 1),
        "pct_change_30d": round((last / ref30 - 1) * 100, 1),
        "trading_days_available": len(closes),
    }


def _alpaca_history(symbol: str, days: int = 90) -> dict | None:
    try:
        from alpaca.data.enums import DataFeed
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        client = StockHistoricalDataClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
        req = StockBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=TimeFrame.Day,
            start=datetime.now(timezone.utc) - timedelta(days=days),
            feed=DataFeed.IEX,  # SIP wäre im Free-Tier für aktuelle Daten gesperrt
        )
        bars = client.get_stock_bars(req).data.get(symbol, [])
        data = summarize_closes([b.close for b in bars])
        if data:
            data["source"] = "alpaca-iex"
        return data
    except Exception as e:
        log.warning("Alpaca-Kurs für %s nicht verfügbar: %s", symbol, e)
        return None


def _yfinance_history(symbol: str) -> dict | None:
    try:
        import yfinance as yf

        ticker = yf.Ticker(symbol)
        hist = ticker.history(period="3mo", interval="1d")
        data = summarize_closes(list(hist["Close"]))
        if data:
            data["source"] = "yfinance"
            try:
                data["currency"] = ticker.fast_info.get("currency")
            except Exception:
                pass
        return data
    except Exception as e:
        log.warning("yfinance-Kurs für %s nicht verfügbar: %s", symbol, e)
        return None


def _finnhub_quote(symbol: str) -> dict | None:
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return None
    try:
        r = requests.get(f"{FINNHUB_URL}/quote", params={"symbol": symbol, "token": key}, timeout=10)
        r.raise_for_status()
        q = r.json()
        if not q or not q.get("c"):
            return None
        return {
            "current_price": q["c"],
            "pct_change_1d": round((q["c"] / q["pc"] - 1) * 100, 1) if q.get("pc") else None,
            "pct_change_5d": None,
            "pct_change_30d": None,
            "source": "finnhub",
        }
    except requests.RequestException as e:
        # Nicht die Exception selbst loggen: Ihre URL enthält den API-Key.
        status = e.response.status_code if e.response is not None else "keine Antwort"
        log.warning("Finnhub-Quote für %s nicht verfügbar: %s (%s)", symbol, type(e).__name__, status)
        return None


def get_market_data(symbol: str, region: str) -> dict | None:
    """Beste verfügbare Quelle je Region. None = nicht verifizierbar."""
    if region == "US":
        return _alpaca_history(symbol) or _yfinance_history(symbol) or _finnhub_quote(symbol)
    return _yfinance_history(symbol) or _finnhub_quote(symbol)


def ground_candidates(proposals: list[dict]) -> dict:
    """Marktdaten je vorgeschlagenem Ticker. Nicht verifizierbare Ticker -> None."""
    return {p["symbol"]: get_market_data(p["symbol"], p.get("region", "OTHER")) for p in proposals}


def fetch_analyst_trends(symbols: list[str], regions: dict[str, str]) -> dict:
    """Analysten-Konsens (Finnhub, optional). Im Free-Tier nur für US-Aktien."""
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return {}
    out = {}
    for s in symbols:
        if regions.get(s) != "US":
            continue
        try:
            r = requests.get(f"{FINNHUB_URL}/stock/recommendation", params={"symbol": s, "token": key}, timeout=10)
            r.raise_for_status()
            data = r.json()
            if data:
                out[s] = data[0]
        except requests.RequestException:
            continue
    return out


def fetch_recent_news(symbols: list[str], hours_back: int = 168, limit: int = 40) -> list[dict]:
    """News der letzten Tage (Alpaca, nur US-Ticker sinnvoll). Gibt bei Fehlern [] zurück."""
    symbols = [s for s in symbols if "." not in s]  # Alpaca kennt keine ".DE"-Ticker
    if not symbols:
        return []
    try:
        from alpaca.data.historical.news import NewsClient
        from alpaca.data.requests import NewsRequest

        client = NewsClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
        req = NewsRequest(
            symbols=",".join(symbols),  # alpaca-py erwartet einen kommagetrennten String
            start=datetime.now(timezone.utc) - timedelta(hours=hours_back),
            limit=limit,
        )
        news = client.get_news(req).data.get("news", [])
        return [
            {"headline": n.headline, "symbols": n.symbols, "created_at": str(n.created_at), "source": n.source}
            for n in news
        ]
    except Exception as e:
        log.warning("News nicht verfügbar: %s", e)
        return []


def price_for_track_record(symbol: str) -> float | None:
    """Aktueller Kurs für die Erfolgsmessung früherer Vorschläge. Region wird aus dem Suffix geraten."""
    region = "US" if "." not in symbol else "EU"
    data = get_market_data(symbol, region)
    return data["current_price"] if data else None
