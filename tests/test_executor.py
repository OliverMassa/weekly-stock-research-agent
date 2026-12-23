from types import SimpleNamespace

from alpaca.trading.enums import OrderSide, QueryOrderStatus

import executor


def test_open_order_symbols_are_split_by_side():
    requests = []
    orders = [
        SimpleNamespace(symbol="AAPL", side=OrderSide.BUY),
        SimpleNamespace(symbol="MSFT", side=OrderSide.SELL),
    ]
    client = SimpleNamespace(get_orders=lambda req: requests.append(req) or orders)

    assert executor.get_open_order_symbols(client) == {"buy": {"AAPL"}, "sell": {"MSFT"}}
    assert requests[0].status == QueryOrderStatus.OPEN and requests[0].limit == 500
