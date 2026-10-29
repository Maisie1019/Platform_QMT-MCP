"""One cash/lot/liquidity fill path for historical replay and local paper."""

import math
from datetime import datetime
from zoneinfo import ZoneInfo


def check_window(now, policy):
    if (
        policy == "session_open_reference"
        and not "09:30:00" <= now.strftime("%H:%M:%S") < "09:31:00"
    ):
        raise ValueError("Session-open execution window has closed; late orders are refused")


def validate_instruments(rules, symbols):
    if set(rules) != set(symbols):
        raise ValueError("Explicit per-instrument rules are required for the complete universe")
    supported = {
        "asset_class": "stock_etf",
        "lot_size": 100,
        "price_tick": 0.001,
        "t_plus": 1,
        "volume_multiplier": 100,
    }
    if any(rule != supported for rule in rules.values()):
        raise ValueError("This engine supports the reviewed stock-ETF T+1 profile only")
    return rules


def reference_prices(quotes, policy):
    if policy not in {"session_open_reference", "current_quote"}:
        raise ValueError("Unsupported execution policy")
    prices = {}
    for symbol, quote in quotes.items():
        bid, ask = float(quote["bidPrice"][0]), float(quote["askPrice"][0])
        if not 0 < bid <= ask or not math.isfinite(bid + ask):
            raise ValueError("Missing/invalid executable quote levels")
        stamp = datetime.fromtimestamp(float(quote["time"]) / 1000, ZoneInfo("Asia/Shanghai"))
        if (
            policy == "session_open_reference"
            and not "09:30:00" <= stamp.strftime("%H:%M:%S") < "09:31:00"
        ):
            raise ValueError(
                "Session-open policy rejects late quotes; it cannot fall back to 09:35"
            )
        price = float(quote["open"] if policy == "session_open_reference" else quote["lastPrice"])
        if not math.isfinite(price) or price <= 0:
            raise ValueError("Invalid execution reference price")
        prices[symbol] = price
    return prices


def execute_orders(
    portfolio, orders, day, commission, minimum_fee, slippage, liquidity, executable_prices=None
):
    fills, unfilled = [], []
    used = {}
    for order in orders:
        symbol = order["symbol"]
        price = float((executable_prices or {}).get((symbol, order["side"]), order["price"]))
        available = max(0, int(liquidity.get(symbol, 0)) - used.get(symbol, 0))
        quantity = min(order["quantity"], available // 100 * 100)
        if order["side"] == "BUY" and price > 0:
            affordable = (
                int(
                    max(0, portfolio.cash - minimum_fee)
                    / (price * (1 + commission + slippage))
                    / 100
                )
                * 100
            )
            quantity = min(quantity, affordable)
        if price <= 0:
            quantity = 0
        if quantity < order["quantity"]:
            unfilled.append(
                dict(
                    order,
                    quantity=order["quantity"] - quantity,
                    date=day,
                    reason="liquidity_or_cash_remainder",
                )
            )
        if quantity:
            fill = dict(
                order, quantity=quantity, price=price, slippage_cost=quantity * price * slippage
            )
            fills.extend(portfolio.fill([fill], day, commission, minimum_fee))
            used[symbol] = used.get(symbol, 0) + quantity
    return fills, unfilled
