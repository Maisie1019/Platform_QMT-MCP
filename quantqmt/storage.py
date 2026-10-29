"""Transactional paper account; a strategy can rebalance at most once per day."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from .engine import Portfolio, plan_orders
from .execution import execute_orders
from .provenance import fingerprint
from .risk import loss_reason, validate_orders


class PaperStore:
    def __init__(self, path, initial_cash):
        if not math.isfinite(initial_cash) or initial_cash <= 0:
            raise ValueError("Initial paper capital must be finite and positive")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS rebalances (day TEXT PRIMARY KEY, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS marks (day TEXT PRIMARY KEY, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS controls (key TEXT PRIMARY KEY, data TEXT)")
            created = db.execute(
                "INSERT OR IGNORE INTO account VALUES (1, ?)",
                (json.dumps(asdict(Portfolio(initial_cash))),),
            )
            if created.rowcount:
                db.execute("INSERT INTO controls VALUES ('peak', ?)", (json.dumps(initial_cash),))

    def connect(self):
        return sqlite3.connect(str(self.path), timeout=10)

    def load(self):
        with closing(self.connect()) as db, db:
            return Portfolio(
                **json.loads(db.execute("SELECT data FROM account WHERE id=1").fetchone()[0])
            )

    def bind(self, version):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("SELECT data FROM controls WHERE key='version'").fetchone()
            if saved and json.loads(saved[0]) != version:
                raise ValueError("Paper strategy/code/config version conflict")
            if not saved:
                if db.execute("SELECT 1 FROM rebalances LIMIT 1").fetchone():
                    raise ValueError("Legacy unversioned account needs explicit reviewed migration")
                db.execute("INSERT INTO controls VALUES ('version', ?)", (json.dumps(version),))

    def rebalance(
        self,
        day,
        weights,
        prices,
        *,
        limits=None,
        version=None,
        data_identity=None,
        actions=None,
        quotes=None,
        max_participation=0.1,
        volume_multiplier=100,
        **costs,
    ):
        identity = fingerprint(
            {
                "weights": weights,
                "prices": prices,
                "costs": costs,
                "version": version,
                "data_identity": data_identity,
                "limits": limits,
                "actions": actions,
                "quotes": quotes,
                "max_participation": max_participation,
                "volume_multiplier": volume_multiplier,
            }
        )
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM controls WHERE key='halt'").fetchone():
                raise ValueError("Paper risk halt is latched; inspect account before resuming")
            previous = db.execute("SELECT data FROM rebalances WHERE day=?", (day,)).fetchone()
            if previous:
                if json.loads(previous[0]).get("input_identity") != identity:
                    raise ValueError("Paper input/version conflict for an existing rebalance day")
                return None
            portfolio = Portfolio(
                **json.loads(db.execute("SELECT data FROM account WHERE id=1").fetchone()[0])
            )
            portfolio.settle(day)
            portfolio.corporate_actions(actions or [], day, "open")
            orders = plan_orders(weights, prices, portfolio, use_sale_proceeds=False, **costs)
            before_equity = portfolio.equity(prices)
            if limits is not None:
                validate_orders(weights, orders, portfolio.equity(prices), limits)
            if quotes is not None:
                if not 0 < max_participation <= 1:
                    raise ValueError("Invalid paper quote participation")
                prices_by_side, liquidity = {}, {}
                for order in orders:
                    s, buy = order["symbol"], order["side"] == "BUY"
                    quote = quotes[s]
                    prices_by_side[(s, order["side"])] = float(
                        quote["askPrice" if buy else "bidPrice"][0]
                    )
                    liquidity[s] = int(
                        float(quote["askVol" if buy else "bidVol"][0])
                        * volume_multiplier
                        * max_participation
                    )
            else:
                prices_by_side = {}
                liquidity = {o["symbol"]: o["quantity"] for o in orders}
            fills, unfilled = execute_orders(
                portfolio,
                orders,
                day,
                costs.get("commission", 0.0003),
                costs.get("min_commission", 5),
                costs.get("slippage", 0),
                liquidity,
                prices_by_side,
            )
            if any(
                f["quantity"] * f["price"] > costs.get("max_order_value", 1_000_000) for f in fills
            ):
                raise ValueError("Executable order notional exceeds the configured limit")
            if limits is not None:
                valuation = {
                    s: float((quotes or {}).get(s, {}).get("lastPrice", prices[s])) for s in prices
                }
                nav = portfolio.equity(valuation)
                if not math.isfinite(nav) or nav <= 0:
                    raise ValueError("Executable fills exhaust account equity")
                actual_weights = {s: q * valuation[s] / nav for s, q in portfolio.positions.items()}
                validate_orders(actual_weights, fills, before_equity, limits)
            result = {
                "day": day,
                "fills": fills,
                "unfilled": unfilled,
                "quotes": quotes,
                "account": asdict(portfolio),
                "equity": portfolio.equity(prices),
                "mark_prices": prices,
                "input_identity": identity,
                "version": version,
                "data_identity": data_identity,
            }
            db.execute("UPDATE account SET data=? WHERE id=1", (json.dumps(asdict(portfolio)),))
            db.execute("INSERT INTO rebalances VALUES (?, ?)", (day, json.dumps(result)))
            return result

    def status(self):
        with closing(self.connect()) as db:
            halt = db.execute("SELECT data FROM controls WHERE key='halt'").fetchone()
            return {
                "halted": bool(halt),
                "halt": json.loads(halt[0]) if halt else None,
                "marks": [
                    json.loads(r[0]) for r in db.execute("SELECT data FROM marks ORDER BY day")
                ],
            }

    def mark(
        self, day, prices, observed_at, *, final=False, limits=None, actions=None, source=None
    ):
        stamp = pd.Timestamp(observed_at)
        if stamp.tzinfo is None:
            raise ValueError("Mark time must have a timezone")
        stamp = stamp.tz_convert("Asia/Shanghai")
        if str(stamp.date()) != day or (final and stamp.strftime("%H:%M:%S") < "15:00:00"):
            raise ValueError("Close mark date/time does not match the completed session")
        if any(not math.isfinite(p) or p <= 0 for p in prices.values()):
            raise ValueError("Invalid mark prices")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            account = Portfolio(
                **json.loads(db.execute("SELECT data FROM account WHERE id=1").fetchone()[0])
            )
            saved = db.execute("SELECT data FROM marks WHERE day=?", (day,)).fetchone()
            if saved and final:
                saved = json.loads(saved[0])
                if (
                    saved["final"]
                    and prices == saved["marks"]
                    and stamp == pd.Timestamp(saved["observed_at"])
                ):
                    return saved
            if day < account.day or not set(account.positions) <= set(prices):
                raise ValueError("Mark date/held-symbol coverage invalid")
            prior = [json.loads(r[0]) for r in db.execute("SELECT data FROM marks ORDER BY day")]
            if prior and stamp < pd.Timestamp(prior[-1]["observed_at"]):
                raise ValueError("Cannot move mark time backwards")
            if prior and prior[-1]["day"] == day and prior[-1]["final"]:
                if (
                    final
                    and stamp == pd.Timestamp(prior[-1]["observed_at"])
                    and prices == prior[-1]["marks"]
                ):
                    return prior[-1]
                raise ValueError("A finalized close mark is immutable")
            account.settle(day)
            account.corporate_actions(actions or [], day, "open")
            if final:
                account.corporate_actions(actions or [], day, "close")
            equity = account.equity(prices)
            previous_close = next(
                (r["equity"] for r in reversed(prior) if r["final"] and r["day"] < day), None
            )
            saved_peak = db.execute("SELECT data FROM controls WHERE key='peak'").fetchone()
            peak = max(
                [r["equity"] for r in prior]
                + [equity, json.loads(saved_peak[0]) if saved_peak else equity]
            )
            reason = loss_reason(equity, previous_close, peak, limits) if limits else ""
            result = {
                "day": day,
                "observed_at": stamp.isoformat(),
                "final": final,
                "cash": account.cash,
                "positions": account.positions,
                "marks": prices,
                "receivables": sum(c["receivable"] for c in account.entitlements.values()),
                "equity": equity,
                "halt_reason": reason,
            }
            result["source"] = source
            if reason:
                db.execute(
                    "INSERT OR REPLACE INTO controls VALUES ('halt', ?)", (json.dumps(result),)
                )
            db.execute("INSERT OR REPLACE INTO marks VALUES (?, ?)", (day, json.dumps(result)))
            db.execute("INSERT OR REPLACE INTO controls VALUES ('peak', ?)", (json.dumps(peak),))
            db.execute("UPDATE account SET data=? WHERE id=1", (json.dumps(asdict(account)),))
            return result
