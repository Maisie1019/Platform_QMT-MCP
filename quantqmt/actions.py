"""Explicit record/ex/payment accounting; vendor factors alone are not cash events."""

import math
from datetime import date


def apply_actions(portfolio, events, day, phase):
    for event in events:
        key = event["id"]
        record, ex, payment = (event[k] for k in ("record_date", "ex_date", "payment_date"))
        for stamp in (record, ex, payment):
            date.fromisoformat(stamp)
        cash = float(event.get("cash_per_share", 0))
        split = float(event.get("split_factor", 1))
        if (
            not record < ex <= payment
            or not math.isfinite(cash)
            or cash < 0
            or not math.isfinite(split)
            or split <= 0
        ):
            raise ValueError("Invalid corporate action dates/cash/split")
        if key in portfolio.paid_actions:
            continue
        if phase == "close" and day == record:
            portfolio.entitlements.setdefault(
                key,
                {
                    "quantity": portfolio.positions.get(event["symbol"], 0),
                    "receivable": 0.0,
                    "ex_applied": False,
                },
            )
        claim = portfolio.entitlements.get(key)
        if claim is None:
            if phase == "open" and day >= ex and portfolio.positions.get(event["symbol"], 0):
                raise ValueError(
                    "Missing record-date entitlement; cannot assume dividend ownership"
                )
            continue
        if phase == "open" and day >= ex and not claim["ex_applied"]:
            symbol = event["symbol"]
            for mapping in (portfolio.positions, portfolio.available):
                quantity = mapping.get(symbol, 0) * split
                if not float(quantity).is_integer() or quantity % 100:
                    raise ValueError(
                        "Fractional/odd-lot corporate action requires an explicit settlement rule"
                    )
                if symbol in mapping:
                    mapping[symbol] = int(quantity)
            claim["receivable"] = claim["quantity"] * cash
            claim["ex_applied"] = True
        if phase == "open" and day >= payment and claim["ex_applied"]:
            portfolio.cash += claim["receivable"]
            del portfolio.entitlements[key]
            portfolio.paid_actions.append(key)
