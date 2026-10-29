"""Independent arithmetic over saved raw fills, actions and daily marks."""

import json
import math

import pandas as pd


def audit_account(equity, fills, bars, initial_cash, actions):
    cash, positions, claims = float(initial_cash), {}, {}
    for _, row in equity.iterrows():
        day = row["date"]
        for event in actions:
            key, symbol = event["id"], event["symbol"]
            if day == event["ex_date"]:
                if key not in claims:
                    return False
                factor = float(event.get("split_factor", 1))
                positions[symbol] = int(positions.get(symbol, 0) * factor)
                claims[key]["amount"] = claims[key]["quantity"] * event.get("cash_per_share", 0)
            if day == event["payment_date"] and key in claims:
                cash += claims[key]["amount"]
                del claims[key]
        day_fills = fills.loc[fills["date"] == day] if len(fills) else fills
        for _, fill in day_fills.iterrows():
            if fill["side"] not in {"BUY", "SELL"}:
                return False
            quantity = float(fill["quantity"])
            if quantity <= 0 or not quantity.is_integer():
                return False
            direction = 1 if fill["side"] == "BUY" else -1
            positions[fill["symbol"]] = positions.get(fill["symbol"], 0) + direction * int(quantity)
            cash -= direction * quantity * fill["price"] + fill["fee"] + fill["slippage_cost"]
        for event in actions:
            if day == event["record_date"]:
                claims[event["id"]] = {"quantity": positions.get(event["symbol"], 0), "amount": 0}
        reported = json.loads(row["positions"])
        if {k: v for k, v in positions.items() if v} != {k: v for k, v in reported.items() if v}:
            return False
        marks = {s: float(frame.loc[pd.Timestamp(day), "close"]) for s, frame in bars.items()}
        supplied = json.loads(row["marks"])
        if set(supplied) != set(marks) or any(abs(supplied[s] - marks[s]) > 1e-9 for s in marks):
            return False
        nav = (
            cash
            + sum(q * marks[s] for s, q in positions.items())
            + sum(c["amount"] for c in claims.values())
        )
        if (
            not math.isfinite(nav)
            or abs(nav - row["equity"]) > 1e-6
            or abs(cash - row["cash"]) > 1e-6
        ):
            return False
    return not equity.empty
