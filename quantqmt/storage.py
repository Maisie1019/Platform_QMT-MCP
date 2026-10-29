"""Transactional paper account; a strategy can rebalance at most once per day."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from .engine import Portfolio, plan_orders
from .provenance import fingerprint


class PaperStore:
    def __init__(self, path, initial_cash):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS rebalances (day TEXT PRIMARY KEY, data TEXT)")
            db.execute(
                "INSERT OR IGNORE INTO account VALUES (1, ?)",
                (json.dumps(asdict(Portfolio(initial_cash))),),
            )

    def connect(self):
        return sqlite3.connect(str(self.path), timeout=10)

    def load(self):
        with closing(self.connect()) as db, db:
            return Portfolio(
                **json.loads(db.execute("SELECT data FROM account WHERE id=1").fetchone()[0])
            )

    def rebalance(self, day, weights, prices, **costs):
        identity = fingerprint({"weights": weights, "prices": prices, "costs": costs})
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT data FROM rebalances WHERE day=?", (day,)).fetchone()
            if previous:
                if json.loads(previous[0]).get("input_identity") != identity:
                    raise ValueError("Paper input/version conflict for an existing rebalance day")
                return None
            portfolio = Portfolio(
                **json.loads(db.execute("SELECT data FROM account WHERE id=1").fetchone()[0])
            )
            portfolio.settle(day)
            orders = plan_orders(weights, prices, portfolio, **costs)
            fills = portfolio.fill(
                orders, day, costs.get("commission", 0.0003), costs.get("min_commission", 5)
            )
            result = {
                "day": day,
                "fills": fills,
                "account": asdict(portfolio),
                "equity": portfolio.equity(prices),
                "mark_prices": prices,
                "input_identity": identity,
            }
            db.execute("UPDATE account SET data=? WHERE id=1", (json.dumps(asdict(portfolio)),))
            db.execute("INSERT INTO rebalances VALUES (?, ?)", (day, json.dumps(result)))
            return result
