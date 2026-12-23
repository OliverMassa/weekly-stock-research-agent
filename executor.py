"""
executor.py
-----------
Orders im Alpaca-Paper-Konto. Läuft ausschließlich mit Fake-Geld, solange
ALPACA_PAPER=true gesetzt ist (Standard).
"""

import os

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest

from risk_guard import calc_position_size


def get_trading_client() -> TradingClient:
    paper = os.environ.get("ALPACA_PAPER", "true").lower() == "true"
    return TradingClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"], paper=paper)


def get_current_positions(client: TradingClient) -> dict[str, float]:
    return {p.symbol: float(p.qty) for p in client.get_all_positions()}


def get_open_order_symbols(client: TradingClient) -> dict[str, set[str]]:
    """Symbole mit offenen, noch nicht (vollständig) ausgeführten Orders: {"buy": {...}, "sell": {...}}."""
    orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500))  # Standard wären nur 50
    return {
        "buy": {o.symbol for o in orders if o.side == OrderSide.BUY},
        "sell": {o.symbol for o in orders if o.side == OrderSide.SELL},
    }


def execute_buy(client: TradingClient, proposal: dict, price: float, config: dict) -> dict:
    symbol = proposal["symbol"]
    qty = calc_position_size(client.get_account(), price, config)
    if qty <= 0:
        return {"symbol": symbol, "status": "skipped", "reason": "Positionsgröße 0 (Kurs oder Konto)"}
    order = client.submit_order(MarketOrderRequest(
        symbol=symbol, qty=qty, side=OrderSide.BUY, time_in_force=TimeInForce.DAY,
    ))
    return {"symbol": symbol, "status": "submitted", "side": "buy", "qty": qty, "order_id": str(order.id)}


def execute_sell(client: TradingClient, symbol: str) -> dict:
    held = get_current_positions(client).get(symbol, 0)
    if held <= 0:
        return {"symbol": symbol, "status": "skipped", "reason": "keine Position vorhanden"}
    order = client.submit_order(MarketOrderRequest(
        symbol=symbol, qty=int(held), side=OrderSide.SELL, time_in_force=TimeInForce.DAY,
    ))
    return {"symbol": symbol, "status": "submitted", "side": "sell", "qty": int(held), "order_id": str(order.id)}
