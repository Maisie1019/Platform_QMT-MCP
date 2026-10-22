"""Long-only futures account with explicit margin and variation PnL.

There is deliberately no inheritance from the equity cash account: a futures
purchase reserves margin, while changes in contract value change equity.
"""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ContractSpec:
    symbol: str
    multiplier: float
    margin_rate: float
    commission_rate: float = 0.0003
    fee_per_lot: float = 0.

    def __post_init__(self):
        values = (self.multiplier, self.margin_rate, self.commission_rate, self.fee_per_lot)
        if not all(math.isfinite(value) for value in values):
            raise ValueError('contract parameters must be finite')
        if self.multiplier <= 0 or not 0 < self.margin_rate <= 1:
            raise ValueError('invalid multiplier or margin rate')
        if self.commission_rate < 0 or self.fee_per_lot < 0:
            raise ValueError('negative fees')

    def fee(self, quantity, price):
        return abs(quantity) * (price * self.multiplier * self.commission_rate + self.fee_per_lot)


class FuturesPortfolio:
    """Mark holdings to prices; perform each trade atomically or leave state intact."""

    def __init__(self, initial_equity):
        if not math.isfinite(initial_equity) or initial_equity <= 0:
            raise ValueError('initial equity must be positive')
        self.initial_equity = float(initial_equity)
        self.equity = float(initial_equity)
        self.positions = {}
        self.marks = {}
        self.specs = {}
        self.gross_pnl = 0.
        self.fees = 0.

    @staticmethod
    def _price(value):
        if not math.isfinite(value) or value <= 0:
            raise ValueError('invalid mark price')
        return float(value)

    def margin(self, specs):
        return sum(quantity * self.marks[symbol] * specs[symbol].multiplier * specs[symbol].margin_rate
                   for symbol, quantity in self.positions.items())

    def available(self, specs):
        return self.equity - self.margin(specs)

    def mark(self, prices, specs):
        if not set(self.positions).issubset(prices):
            raise ValueError('missing mark for a held position')
        checked = {symbol: self._price(prices[symbol]) for symbol in self.positions}
        pnl = sum(quantity * specs[symbol].multiplier * (checked[symbol] - self.marks[symbol])
                  for symbol, quantity in self.positions.items())
        self.equity += pnl
        self.gross_pnl += pnl
        self.marks.update(checked)

    def target_lots(self, weights, references, specs):
        fractions = list(weights.values())
        if (not fractions or not all(math.isfinite(value) and value >= 0 for value in fractions)
                or sum(fractions) > 1 + 1e-9 or self.equity <= 0):
            raise ValueError('invalid unlevered target weights or insolvent account')
        return {symbol: math.floor(self.equity * weight /
                                  (self._price(references[symbol]) * specs[symbol].multiplier))
                for symbol, weight in weights.items()}

    def trade(self, spec, delta, price):
        if type(delta) is not int or delta == 0:
            raise ValueError('quantity must be a nonzero integer number of lots')
        price = self._price(price)
        held = self.positions.get(spec.symbol, 0)
        resulting = held + delta
        if resulting < 0:
            raise ValueError('short positions are outside this strategy contract')
        pnl = held * spec.multiplier * (price - self.marks.get(spec.symbol, price))
        fee = spec.fee(delta, price)
        equity = self.equity + pnl - fee
        required = resulting * price * spec.multiplier * spec.margin_rate
        required += sum(quantity * self.marks[symbol] * self.specs[symbol].multiplier
                        * self.specs[symbol].margin_rate
                        for symbol, quantity in self.positions.items() if symbol != spec.symbol)
        if equity < required - 1e-8:
            raise ValueError('insufficient margin')
        self.equity = equity
        self.gross_pnl += pnl
        self.fees += fee
        if resulting:
            self.positions[spec.symbol] = resulting
            self.marks[spec.symbol] = price
            self.specs[spec.symbol] = spec
        else:
            self.positions.pop(spec.symbol, None)
            self.marks.pop(spec.symbol, None)
            self.specs.pop(spec.symbol, None)
