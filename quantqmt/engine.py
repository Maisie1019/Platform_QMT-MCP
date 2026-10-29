"""Share/cash ledger shared by historical replay and local paper trading."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import pandas as pd

from .actions import apply_actions
from .execution import execute_orders
from .market import close_matrix, completed_weights, signal_matrix


@dataclass
class Portfolio:
    cash: float
    positions: dict[str, int] = field(default_factory=dict)
    available: dict[str, int] = field(default_factory=dict)
    day: str = ""
    entitlements: dict = field(default_factory=dict)
    paid_actions: list = field(default_factory=list)

    def settle(self, day: str):
        if day != self.day:
            if self.day and day < self.day:
                raise ValueError("Cannot move a portfolio backwards in time")
            self.available = self.positions.copy()
            self.day = day

    def equity(self, prices):
        return (
            self.cash
            + sum(q * prices[s] for s, q in self.positions.items())
            + sum(c["receivable"] for c in self.entitlements.values())
        )

    def corporate_actions(self, events, day, phase):
        apply_actions(self, events, day, phase)

    def fill(self, orders, day, commission=0.0003, min_commission=5.0):
        self.settle(day)
        fills = []
        for order in orders:
            symbol, qty, price = order["symbol"], order["quantity"], order["price"]
            if qty <= 0 or qty % 100 or not math.isfinite(price) or price <= 0:
                raise ValueError("Invalid lot/price")
            value = qty * price
            fee = max(min_commission, value * commission)
            slippage_cost = float(order.get("slippage_cost", 0.0))
            if not math.isfinite(slippage_cost) or slippage_cost < 0:
                raise ValueError("Invalid slippage cost")
            if order["side"] == "BUY":
                if value + fee + slippage_cost > self.cash + 1e-8:
                    raise ValueError("Insufficient cash")
                self.cash -= value + fee + slippage_cost
                self.positions[symbol] = self.positions.get(symbol, 0) + qty
            elif order["side"] == "SELL":
                if qty > self.available.get(symbol, 0):
                    raise ValueError("Insufficient settled shares (T+1)")
                if self.cash + value - fee - slippage_cost < -1e-8:
                    raise ValueError("Sale fees exceed available cash and proceeds")
                self.cash += value - fee - slippage_cost
                self.positions[symbol] -= qty
                self.available[symbol] -= qty
            else:
                raise ValueError("Invalid side")
            fills.append(dict(order, date=day, fee=fee, slippage_cost=slippage_cost))
        return fills


def plan_orders(
    weights,
    prices,
    portfolio,
    commission=0.0003,
    min_commission=5.0,
    slippage=0.0,
    max_order_value=1_000_000,
    use_sale_proceeds=True,
):
    if not weights or any(not math.isfinite(w) or w < 0 for w in weights.values()):
        raise ValueError("Weights must be finite and nonnegative")
    if sum(weights.values()) > 1 + 1e-9:
        raise ValueError("Long-only ETF weights must sum to <= 1")
    universe = set(weights) | set(portfolio.positions)
    if not universe <= set(prices) or any(
        not math.isfinite(prices[s]) or prices[s] <= 0 for s in universe
    ):
        raise ValueError("Missing/nonfinite/nonpositive mark prices")
    if not (0 <= commission < 1 and 0 <= slippage < 1 and min_commission >= 0):
        raise ValueError("Invalid costs")
    equity = portfolio.equity(prices)
    if not math.isfinite(equity) or equity <= 0 or portfolio.cash < 0:
        raise ValueError("Invalid account equity/cash")
    targets = {s: int(equity * weights.get(s, 0) / prices[s] / 100) * 100 for s in universe}
    cash = portfolio.cash
    orders = []
    for side in ("SELL", "BUY"):
        for s in sorted(universe):
            delta = targets[s] - portfolio.positions.get(s, 0)
            qty = max(0, delta if side == "BUY" else -delta)
            # Reference price is market data; implementation cost is a separate cash debit.
            price = float(prices[s])
            if price <= 0:
                raise ValueError("Rounded price is zero")
            if side == "SELL":
                qty = min(qty, portfolio.available.get(s, 0)) // 100 * 100
            else:
                affordable = (
                    int(max(0, cash - min_commission) / (price * (1 + commission + slippage)) / 100)
                    * 100
                )
                qty = min(qty, affordable)
            if qty == 0:
                continue
            value = qty * price
            if value > max_order_value:
                raise ValueError(f"{s}: order value exceeds configured limit")
            fee = max(min_commission, value * commission)
            slippage_cost = value * slippage
            if side == "BUY":
                cash -= value + fee + slippage_cost
            elif use_sale_proceeds:
                cash += value - fee - slippage_cost
            orders.append(
                {
                    "symbol": s,
                    "side": side,
                    "quantity": qty,
                    "price": price,
                    "slippage_cost": slippage_cost,
                }
            )
    return orders


def replay(
    bars,
    strategy,
    initial_cash=1_000_000,
    commission=0.0003,
    min_commission=5,
    slippage=0.0005,
    max_order_value=1_000_000,
    max_participation=0.1,
    volume_multiplier=100,
    use_sale_proceeds=False,
    corporate_actions=None,
):
    if (
        not 0 < max_participation <= 1
        or not math.isfinite(volume_multiplier)
        or volume_multiplier <= 0
    ):
        raise ValueError("Invalid participation/volume units")
    prices = close_matrix(bars)
    signals_prices = signal_matrix(bars, corporate_actions or [])
    if len(prices) < 3:
        raise ValueError("Need at least three daily bars")
    portfolio = Portfolio(initial_cash)
    records, fills, signals, rejected = [], [], [], []
    for i, date in enumerate(prices.index):
        day = date.strftime("%Y-%m-%d")
        portfolio.settle(day)
        before_actions = portfolio.cash
        portfolio.corporate_actions(corporate_actions or [], day, "open")
        action_cashflow = portfolio.cash - before_actions
        if i >= 2:
            # Prefix-only strategy evaluation: never expose today's bar to the signal.
            weights = completed_weights(strategy, signals_prices.iloc[:i])
            signals.append(dict(weights, date=prices.index[i - 1]))
            opens = {s: float(b.loc[date, "open"]) for s, b in bars.items()}
            orders = plan_orders(
                weights,
                opens,
                portfolio,
                commission,
                min_commission,
                slippage,
                max_order_value,
                use_sale_proceeds=use_sale_proceeds,
            )
            liquidity = {}
            for order in orders:
                s = order["symbol"]
                bar = bars[s].loc[date]
                # A daily volume cap is an upper bound, not proof of opening-auction liquidity.
                reference_volume = min(float(bar["volume"]), float(bars[s].iloc[i - 1]["volume"]))
                cap = int(reference_volume * volume_multiplier * max_participation / 100) * 100
                blocked = (
                    cap == 0
                    or (
                        order["side"] == "BUY"
                        and "up_limit" in bar
                        and order["price"] >= bar["up_limit"]
                    )
                    or (
                        order["side"] == "SELL"
                        and "down_limit" in bar
                        and order["price"] <= bar["down_limit"]
                    )
                )
                if blocked:
                    cap = 0
                liquidity[s] = cap
            actual, remainder = execute_orders(
                portfolio, orders, day, commission, min_commission, slippage, liquidity
            )
            fills.extend(actual)
            rejected.extend(remainder)
        marked = prices.loc[date].to_dict()
        portfolio.corporate_actions(corporate_actions or [], day, "close")
        records.append(
            {
                "date": date,
                "cash": portfolio.cash,
                "equity": portfolio.equity(marked),
                "positions": json.dumps(portfolio.positions, sort_keys=True),
                "marks": json.dumps(marked, sort_keys=True),
                "receivables": sum(c["receivable"] for c in portfolio.entitlements.values()),
                "action_cashflow": action_cashflow,
            }
        )
    equity = pd.DataFrame(records).set_index("date")
    equity["returns"] = equity["equity"].pct_change(fill_method=None).fillna(0)
    return {
        "equity": equity,
        "fills": pd.DataFrame(fills),
        "signals": pd.DataFrame(signals),
        "rejected": pd.DataFrame(rejected),
    }
