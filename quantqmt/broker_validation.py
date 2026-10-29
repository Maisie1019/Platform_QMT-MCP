"""One-lot simulation checks and read-only broker reconciliation."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta


def validation_order(config, symbol, quote, cash, *, now):
    if symbol not in config["symbols"]:
        raise ValueError("Validation symbol must belong to the ETF allowlist")
    age = now - float(quote.get("time", 0)) / 1000
    mark = float(quote.get("lastPrice", 0))
    if not 0 <= age <= config["max_quote_age_seconds"] or not math.isfinite(mark) or mark <= 0:
        raise ValueError("Validation requires a fresh positive quote")
    price = round(mark * (1 + config["slippage"]), 3)
    value = 100 * price
    if price <= 0 or value > config["max_order_value"]:
        raise ValueError("Validation order exceeds configured value limit")
    fee = max(config["min_commission"], value * config["commission"])
    if not math.isfinite(cash) or cash < value + fee:
        raise ValueError("Insufficient simulation available cash for one lot")
    return {"symbol": symbol, "side": "BUY", "quantity": 100, "price": price}


def _symbol(record):
    return str(record.get("m_strInstrumentID", "")) + "." + str(record.get("m_strExchangeID", ""))


def reconcile_orders(request, response, snapshot):
    """Only matching deal records establish fills; dispatch return never does."""
    for row in snapshot["orders"] + snapshot["deals"]:
        explicit_account = row.get("m_strAccountID")
        if (
            explicit_account
            and request.get("account")
            and str(explicit_account) != str(request["account"])
        ):
            raise ValueError("Broker order/deal account conflicts with the requested account")
    expected_day = ""
    if request.get("created"):
        stamp = datetime.fromtimestamp(float(request["created"]), UTC) + timedelta(hours=8)
        expected_day = stamp.strftime("%Y%m%d")
    results = []
    for number, planned in enumerate(request["orders"]):
        remark = request["id"][-48:] + "_" + str(number)
        orders = [
            row
            for row in snapshot["orders"]
            if str(row.get("m_strRemark", "")) == remark and _symbol(row) == planned["symbol"]
        ]
        system_ids = {str(row["m_strOrderSysID"]) for row in orders if row.get("m_strOrderSysID")}
        deals, seen = [], set()
        for row in snapshot["deals"]:
            matches = str(row.get("m_strRemark", "")) == remark or (
                bool(row.get("m_strOrderSysID")) and str(row["m_strOrderSysID"]) in system_ids
            )
            if not matches or _symbol(row) != planned["symbol"]:
                continue
            trade_day = str(row.get("m_strTradeDate", "")).replace("-", "").replace("/", "")[:8]
            if expected_day and trade_day and trade_day != expected_day:
                continue
            # Broker IDs can repeat across days. Undated records need the unique remark.
            if expected_day and not trade_day and str(row.get("m_strRemark", "")) != remark:
                continue
            trade_id = str(row.get("m_strTradeID", ""))
            key = (
                trade_id,
                str(row.get("m_strOrderSysID", "")),
                str(row.get("m_strTradeDate", "")),
            )
            if trade_id and key in seen:
                continue
            seen.add(key)
            deals.append(row)
        quantity = 0
        for deal in deals:
            volume = float(deal.get("m_nVolume", -1))
            if not math.isfinite(volume) or volume <= 0 or not volume.is_integer():
                raise ValueError("Invalid broker deal volume; inspect raw account snapshot")
            quantity += int(volume)
        statuses = {int(row.get("m_nOrderStatus", -1)) for row in orders}
        if quantity > planned["quantity"] or len(system_ids) > 1:
            state = "inconsistent"
        elif quantity == planned["quantity"]:
            state = "filled"
        elif quantity > 0:
            state = "partially_filled"
        elif 57 in statuses:
            state = "rejected"
        elif statuses.intersection({53, 54}):
            state = "cancelled"
        elif 56 in statuses:
            state = "awaiting_deals"
        elif orders:
            state = "working"
        else:
            state = "awaiting_broker"
        results.append(
            {
                "planned": planned,
                "remark": remark,
                "state": state,
                "filled_quantity": quantity,
                "broker_orders": orders,
                "deals": deals,
            }
        )
    states = {row["state"] for row in results}
    if states == {"filled"}:
        state = "filled"
    elif "inconsistent" in states:
        state = "inconsistent"
    elif "partially_filled" in states or "filled" in states:
        state = "partially_filled"
    elif response.get("state") == "rejected" and states <= {"awaiting_broker"}:
        state = "rejected"
    elif len(states) == 1:
        state = next(iter(states))
    else:
        state = "mixed"
    return {
        "id": request["id"],
        "state": state,
        "dispatch_state": response.get("state", "pending"),
        "orders": results,
        "note": "Read-only snapshot. Never resubmit an uncertain request or clear its ledger.",
    }
