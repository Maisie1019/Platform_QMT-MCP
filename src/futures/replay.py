"""Daily futures replay and durable records, with no broker side effects."""

import hashlib
import json
import math
import sqlite3
from pathlib import Path

import pandas as pd

from .portfolio import FuturesPortfolio


class FuturesReplay:
    """Execute known daily targets at opens; mark every held contract to close.

    Opens are assumed accessible decision prices, not proof of exchange fills.
    Bid/ask, queue depth and exchange limits require separate runtime validation.
    """

    def __init__(self, specs, initial_equity=1000000., slippage=0.0005):
        if not math.isfinite(slippage) or not 0 <= slippage < 1:
            raise ValueError('invalid slippage')
        self.specs = specs
        self.initial_equity = initial_equity
        self.slippage = slippage

    def run(self, weights, opens, closes, volumes):
        account = FuturesPortfolio(self.initial_equity)
        equity_rows, fills, rejected = [], [], []
        for day, row in weights.sort_index().iterrows():
            if any(not math.isfinite(value) or value < 0 for value in row.dropna()):
                raise ValueError('invalid daily target weights')
            targets = row.dropna().to_dict()
            targets = {symbol: float(weight) for symbol, weight in targets.items() if weight > 0}
            if not targets:
                raise ValueError('missing daily targets')
            symbols = set(targets) | set(account.positions)
            open_prices = opens.loc[day].reindex(list(symbols)).to_dict()
            close_prices = closes.loc[day].reindex(list(symbols)).to_dict()
            # A missing open cannot erase overnight PnL. Freeze the day's orders,
            # then mark holdings to explicitly supplied close valuation prices.
            if not all(math.isfinite(price) and price > 0 for price in open_prices.values()):
                rejected.append(dict(trade_date=day, symbol='BATCH', reason='missing open; frozen'))
            else:
                account.mark(open_prices, self.specs)
                quantities = account.target_lots(targets, open_prices, self.specs)
                changes = {symbol: quantities.get(symbol, 0) - account.positions.get(symbol, 0)
                           for symbol in symbols}
                # Actual close fills release margin; no assumed sale proceeds.
                for symbol, delta in sorted(changes.items(), key=lambda item: (item[1] > 0, item[0])):
                    if delta == 0:
                        continue
                    volume = volumes.at[day, symbol] if symbol in volumes.columns else float('nan')
                    if not math.isfinite(volume) or volume <= 0:
                        rejected.append(dict(trade_date=day, symbol=symbol, reason='no trading volume'))
                        continue
                    price = open_prices[symbol] * (1 + self.slippage * (1 if delta > 0 else -1))
                    spec = self.specs[symbol]
                    # Include every position at current marks; an unfilled roll
                    # close must not silently finance or increase the new leg.
                    other_notional = sum(quantity * account.marks[held] * self.specs[held].multiplier
                                         for held, quantity in account.positions.items() if held != symbol)
                    resulting = account.positions.get(symbol, 0) + delta
                    fee = spec.fee(delta, price)
                    if delta > 0 and other_notional + resulting * price * spec.multiplier > account.equity - fee + 1e-8:
                        # Floor at the executable price, including slippage/fees.
                        affordable = max(0, math.floor((account.equity - other_notional)
                                                       / (price * spec.multiplier * (1 + spec.commission_rate)
                                                          + spec.fee_per_lot)))
                        delta = min(delta, affordable - account.positions.get(symbol, 0))
                    if delta <= 0 and changes[symbol] > 0:
                        rejected.append(dict(trade_date=day, symbol=symbol, reason='gross exposure cap'))
                        continue
                    try:
                        account.trade(spec, int(delta), price)
                    except ValueError as error:
                        rejected.append(dict(trade_date=day, symbol=symbol, reason=str(error)))
                        continue
                    fills.append(dict(trade_date=day, symbol=symbol, quantity=int(delta),
                                      price=price, fee=spec.fee(delta, price),
                                      slippage_cost=abs(delta) * open_prices[symbol] * self.slippage * spec.multiplier))
            account.mark(close_prices, self.specs)
            margin = account.margin(self.specs)
            gross_notional = sum(quantity * account.marks[symbol] * self.specs[symbol].multiplier
                                 for symbol, quantity in account.positions.items())
            equity_rows.append(dict(trade_date=day, equity=account.equity, fees=account.fees,
                                    gross_pnl=account.gross_pnl, margin=margin,
                                    gross_notional=gross_notional,
                                    gross_exposure=gross_notional / account.equity if account.equity > 0 else None,
                                    margin_ratio=margin / account.equity if account.equity > 0 else None,
                                    available=account.equity - margin))
            if account.equity <= 0 or account.equity < margin:
                raise ValueError('account insolvent or maintenance margin breached')
        return dict(equity=pd.DataFrame(equity_rows).set_index('trade_date'),
                    fills=pd.DataFrame(fills), rejected=pd.DataFrame(rejected),
                    portfolio=account)


class PaperLedger:
    """Persist completed paper batches; duplicate identities must bind identical inputs.

    This records PAPER results only. It must never wrap a broker side effect in a
    SQLite transaction: the broker cannot roll back with the database.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as database:
            database.execute('CREATE TABLE IF NOT EXISTS batches '
                             '(identity TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT NOT NULL)')

    def record(self, identity, payload, result):
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(encoded.encode('utf-8')).hexdigest()
        stored = json.dumps(result, ensure_ascii=False, allow_nan=False)
        with sqlite3.connect(self.path) as database:
            database.execute('BEGIN IMMEDIATE')
            previous = database.execute('SELECT digest, result FROM batches WHERE identity=?',
                                        (identity,)).fetchone()
            if previous:
                if previous[0] != digest:
                    raise ValueError('same paper identity has different inputs')
                return json.loads(previous[1])
            database.execute('INSERT INTO batches VALUES (?, ?, ?)', (identity, digest, stored))
        return result
