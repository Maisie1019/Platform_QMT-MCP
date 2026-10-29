# coding: utf-8
# ruff: noqa: F821, UP009
"""Paste this standalone Python 3.6 script into the FULL simulation QMT editor.
Run for data; use Model Trading and bind the configured simulation account for orders.
No third-party imports. Never run this model in a real-money QMT installation.
"""

import datetime
import json
import math
import msvcrt
import os
import re
import sys
import time
import traceback
import uuid
from contextlib import contextmanager

WORKSPACE = "E:/quantcode"
ROOT = WORKSPACE + "/_framework/logs/qmt"
CONFIG = {}
BUSY = False
BRIDGE_VERSION = "20261029.1"


def _read_config():
    path = WORKSPACE + "/_framework/configs/qmt.json"
    with open(path, encoding="utf-8-sig") as stream:
        config = json.load(stream)
    path = WORKSPACE + "/_framework/configs/qmt.local.json"
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as stream:
            config.update(json.load(stream))
    return config


def _atomic(path, value):
    directory = os.path.dirname(path)
    if not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    temporary = path + "." + uuid.uuid4().hex + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, default=_json_value)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _json_value(value):
    if hasattr(value, "item"):
        return value.item()
    raise TypeError("Unsupported QMT value: " + type(value).__name__)


def _now():
    return datetime.datetime.utcnow() + datetime.timedelta(hours=8)


def _session_open():
    now = _now()
    clock = now.strftime("%H:%M:%S")
    return now.weekday() < 5 and (
        "09:30:00" <= clock < "11:30:00" or "13:00:00" <= clock < "14:57:00"
    )


def _runtime_verified():
    install = os.path.normcase(os.path.realpath(CONFIG.get("qmt_install", "")))
    executable = os.path.normcase(os.path.realpath(sys.executable))
    return "模拟" in install and executable.startswith(install + os.sep)


def _bound_account():
    return str(globals().get("account", "") or "")


def _selected_account():
    identity = str(CONFIG.get("simulation_account", ""))
    return identity or _bound_account()


def _symbols(symbols):
    if not symbols or not set(symbols).issubset(set(CONFIG["symbols"])):
        raise ValueError("Symbols must be in the configured ETF allowlist")
    if not all(re.match(r"^(51\d{4}\.SH|159\d{3}\.SZ)$", s) for s in symbols):
        raise ValueError("Only Shanghai/Shenzhen stock ETFs are supported")


def _quotes(context, symbols):
    _symbols(symbols)
    return context.get_full_tick(symbols)


def _object_dict(obj):
    result = {}
    for name in dir(obj):
        if name.startswith("m_"):
            value = getattr(obj, name)
            if isinstance(value, (str, int, float, bool)) or value is None:
                result[name] = value
    return result


def _snapshot():
    identity = _selected_account()
    if not identity:
        raise ValueError(
            "Set simulation_account in qmt.local.json or bind a simulation account in Model Trading"
        )
    assets = get_trade_detail_data(identity, "stock", "account")
    positions = get_trade_detail_data(identity, "stock", "position")
    orders = get_trade_detail_data(identity, "stock", "order")
    deals = get_trade_detail_data(identity, "stock", "deal")
    if not assets or positions is None or orders is None or deals is None:
        raise ValueError("QMT account query failed; no empty-account fallback")
    return {
        "cash": float(assets[0].m_dAvailable),
        "equity": float(assets[0].m_dBalance),
        "positions": [_object_dict(p) for p in positions],
        "orders": [_object_dict(o) for o in orders],
        "deals": [_object_dict(d) for d in deals],
    }


def _history(context, request):
    symbols = request["symbols"]
    _symbols(symbols)
    start, end = request["start"], request["end"]
    if not re.match(r"^\d{8}$", start) or not re.match(r"^\d{8}$", end) or start > end:
        raise ValueError("Expected YYYYMMDD inclusive date bounds")
    if request.get("download"):
        for symbol in symbols:
            download_history_data(symbol, "1d", start, end)
    fields = ["open", "high", "low", "close", "volume", "amount"]
    raw_api = getattr(context, "get_market_data_ex_ori", None)
    getter = raw_api if callable(raw_api) else context.get_market_data_ex
    frames = getter(
        fields,
        symbols,
        period="1d",
        start_time=start,
        end_time=end,
        count=-1,
        dividend_type="none",
        fill_data=False,
        subscribe=False,
    )
    output = {}
    for symbol in symbols:
        frame = frames.get(symbol, [])
        if callable(raw_api):
            names = ["stime"] + fields
            if isinstance(frame, dict):
                if not frame:
                    frame = []
                elif not all(name in frame for name in names):
                    raise ValueError("Missing raw QMT history columns for " + symbol)
                else:
                    if len(set(len(frame[name]) for name in names)) != 1:
                        raise ValueError("Misaligned raw QMT history columns for " + symbol)
                    frame = [
                        {name: frame[name][i] for name in names} for i in range(len(frame["stime"]))
                    ]
            rows = []
            for record in frame:
                if isinstance(record, dict):
                    if not all(name in record for name in names):
                        raise ValueError("Missing raw QMT history columns for " + symbol)
                    index = record["stime"]
                    row = {name: record[name] for name in fields}
                else:
                    if len(record) != len(names):
                        raise ValueError("Unexpected raw QMT history columns for " + symbol)
                    index = record[0]
                    row = {name: record[i + 1] for i, name in enumerate(fields)}
                rows.append(_dated_row(index, row))
        else:
            rows = [_dated_row(index, series.to_dict()) for index, series in frame.iterrows()]
        output[symbol] = rows
    return output


def _dated_row(index, row):
    date = str(index)
    if date.isdigit() and len(date) == 13:
        row["time"] = int(date)
    else:
        row["date"] = date[:8] if date.isdigit() and len(date) in (8, 14) else date
    return row


def _validate_orders(request, context):
    if CONFIG.get("broker_enabled") is not True or not _runtime_verified():
        raise ValueError("Broker disabled, or this is not the configured simulation QMT runtime")
    identity = str(CONFIG.get("simulation_account", ""))
    if not identity or request.get("account") != identity or _bound_account() != identity:
        raise ValueError("Configured, requested and Model Trading bound accounts must match")
    if not _session_open():
        raise ValueError("Outside ETF continuous trading session")
    orders = request.get("orders", [])
    if not orders or len(orders) > len(CONFIG["symbols"]):
        raise ValueError("Empty/oversized order batch")
    symbols = [o["symbol"] for o in orders]
    _symbols(symbols)
    if len(set(symbols)) != len(symbols):
        raise ValueError("Duplicate symbol in one batch")
    quotes = _quotes(context, symbols)
    snapshot = _snapshot()
    # No overlapping batches with pending orders. QMT status 53/54/56/57 are terminal.
    for order in snapshot["orders"]:
        symbol = (
            str(order.get("m_strInstrumentID", "")) + "." + str(order.get("m_strExchangeID", ""))
        )
        if symbol in CONFIG["symbols"] and int(order.get("m_nOrderStatus", -1)) not in (
            53,
            54,
            56,
            57,
        ):
            raise ValueError(
                "Pending/unknown broker order exists; reconcile in QMT before another batch"
            )
    available = {}
    for position in snapshot["positions"]:
        symbol = str(position["m_strInstrumentID"]) + "." + str(position["m_strExchangeID"])
        available[symbol] = int(position["m_nCanUseVolume"])
    cash = snapshot["cash"]
    for order in orders:
        symbol, side, quantity, price = (
            order["symbol"],
            order["side"],
            order["quantity"],
            order["price"],
        )
        if (
            side not in ("BUY", "SELL")
            or type(quantity) is not int
            or quantity <= 0
            or quantity % 100
        ):
            raise ValueError("Invalid order direction/round lot")
        if not math.isfinite(price) or price <= 0 or quantity * price > CONFIG["max_order_value"]:
            raise ValueError("Invalid price/order value")
        quote = quotes[symbol]
        age = time.time() - float(quote["time"]) / 1000
        mark = float(quote["lastPrice"])
        if not 0 <= age <= CONFIG.get("max_quote_age_seconds", 60) or mark <= 0:
            raise ValueError("Missing/stale/nonpositive ETF quote")
        if abs(price / mark - 1) > CONFIG.get("max_limit_deviation", 0.01):
            raise ValueError("Limit price too far from current quote")
        if side == "BUY":
            cash -= quantity * price + max(
                CONFIG.get("min_commission", 5), quantity * price * CONFIG.get("commission", 0.0003)
            )
            if cash < -1e-8:
                raise ValueError(
                    "Insufficient broker available cash; unfilled sales cannot fund purchases"
                )
        elif quantity > available.get(symbol, 0):
            raise ValueError("Insufficient broker sellable shares")


@contextmanager
def _ledger():
    # One OS lock spans validation, durable intent and dispatch across QMT models.
    # Never create a fresh ledger over an existing SQLite submission history.
    if os.path.exists(ROOT + "/bridge.sqlite"):
        raise RuntimeError(
            "Existing legacy bridge.sqlite ledger needs explicit migration; preserve it"
        )
    with open(ROOT + "/bridge.lock", "a+b") as lock:
        deadline = time.monotonic() + 5
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Another QMT bridge holds the request ledger lock") from None
                time.sleep(0.05)
        try:
            # Windows permits a byte-range lock beyond EOF. Seed only AFTER locking:
            # writing the initial byte before acquiring the lock races another model.
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            path = ROOT + "/bridge_ledger.json"
            if os.path.exists(path):
                with open(path, encoding="utf-8-sig") as stream:
                    records = json.load(stream)
                if not isinstance(records, dict):
                    raise ValueError("Invalid request ledger; preserve it for diagnosis")
            else:
                records = {}
            yield records
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def process_request(request, context):
    os.makedirs(ROOT, exist_ok=True)
    identity = request["id"]
    if not re.match(r"^[A-Za-z0-9_]{1,100}$", identity):
        raise ValueError("Invalid request identity")
    with _ledger() as records:
        if identity in records:
            return records[identity]
        response = {"id": identity, "state": "ok", "time": time.time()}
        dispatching = False
        try:
            expires = float(request["expires"])
            if not time.time() < expires <= time.time() + 65:
                raise ValueError("Expired request or invalid lifetime")
            action = request["action"]
            if action == "history":
                response["data"] = _history(context, request)
            elif action == "calendar":
                end = request["end"]
                if not re.match(r"^\d{8}$", end):
                    raise ValueError("Invalid calendar end date")
                start = request.get("start", "")
                if start and not re.match(r"^\d{8}$", start):
                    raise ValueError("Invalid calendar start date")
                count = -1 if start else 1
                dates = context.get_trading_dates(CONFIG["symbols"][0], start, end, count, "1d")
                response["data"] = [str(date) for date in dates]
            elif action == "metadata":
                _symbols(request["symbols"])
                response["data"] = {}
                for symbol in request["symbols"]:
                    item = {"instrument": context.get_instrument_detail(symbol)}
                    try:
                        item["dividend_factors"] = context.get_divid_factors(symbol)
                    except Exception as error:
                        item["dividend_factors_error"] = str(error)
                    response["data"][symbol] = item
            elif action == "quotes":
                response["data"] = _quotes(context, request["symbols"])
            elif action == "account":
                response["data"] = _snapshot()
            elif action == "submit":
                if any(row.get("state") == "uncertain" for row in records.values()):
                    raise ValueError(
                        "An uncertain broker submission exists; reconcile it before new orders"
                    )
                _validate_orders(request, context)
                # Commit BEFORE crossing the broker boundary. A crash means uncertain, never resend.
                response["state"] = "uncertain"
                response["error"] = (
                    "Dispatch started; reconcile broker orders/deals before further action"
                )
                records[identity] = response
                _atomic(ROOT + "/bridge_ledger.json", records)
                dispatching = True
                for number, order in enumerate(request["orders"]):
                    remark = identity[-48:] + "_" + str(number)
                    passorder(
                        23 if order["side"] == "BUY" else 24,
                        1101,
                        request["account"],
                        order["symbol"],
                        11,
                        order["price"],
                        order["quantity"],
                        "quantcode_etf",
                        2,
                        remark,
                        context,
                    )
                response["state"] = "submitted"
                response.pop("error", None)
                response["message"] = (
                    "passorder invoked; this is NOT a fill. Query account orders/deals."
                )
            else:
                raise ValueError("Unsupported bridge action")
        except Exception as error:
            response["state"] = "uncertain" if dispatching else "rejected"
            response["error"] = str(error)
        records[identity] = response
        _atomic(ROOT + "/bridge_ledger.json", records)
        return response


def poll(context):
    global BUSY, CONFIG
    if BUSY:
        return
    BUSY = True
    try:
        CONFIG = _read_config()
        _atomic(
            ROOT + "/heartbeat.json",
            {
                "time": time.time(),
                "python": sys.version.split()[0],
                "model_bound": bool(_bound_account()),
                "simulation_runtime": _runtime_verified(),
                "broker_enabled": CONFIG.get("broker_enabled", False),
                "bridge_version": BRIDGE_VERSION,
            },
        )
        _startup("running")
        directory = ROOT + "/requests"
        os.makedirs(directory, exist_ok=True)
        os.makedirs(ROOT + "/responses", exist_ok=True)
        names = [
            name
            for name in sorted(os.listdir(directory))
            if name.endswith(".json") and not os.path.exists(ROOT + "/responses/" + name)
        ]
        for name in names[:20]:
            path = directory + "/" + name
            response_path = ROOT + "/responses/" + name
            if os.path.exists(response_path):
                continue
            try:
                with open(path, encoding="utf-8-sig") as stream:
                    request = json.load(stream)
                if name != request["id"] + ".json":
                    raise ValueError("Request filename/identity mismatch")
                response = process_request(request, context)
            except Exception as error:
                response = {"id": name[:-5], "state": "rejected", "error": str(error)}
            _atomic(response_path, response)
    except Exception:
        _startup("error", traceback.format_exc())
        print("QuantCode QMT bridge: " + traceback.format_exc())
    finally:
        BUSY = False


def _startup(stage, error=None):
    value = {"time": time.time(), "stage": stage, "python": sys.version.split()[0]}
    if error:
        value["error"] = error
    _atomic(ROOT + "/startup.json", value)
    if error:
        _atomic(ROOT + "/heartbeat.json", {"time": 0, "startup_failed": True})


def init(ContextInfo):
    global CONFIG
    try:
        _startup("initializing")
        CONFIG = _read_config()
        ContextInfo.set_universe(CONFIG["symbols"])
        if _selected_account():
            ContextInfo.set_account(_selected_account())
        ContextInfo.run_time("poll", "2nSecond", "2020-01-01 09:00:00")
        _startup("waiting_for_timer")
        print("QuantCode bridge initialized; waiting for poll timer heartbeat.")
    except Exception:
        _startup("error", traceback.format_exc())
        raise


def handlebar(ContextInfo):
    # Historical bar evaluation NEVER dispatches requests.
    pass


def stop(ContextInfo):
    _atomic(ROOT + "/heartbeat.json", {"time": 0, "stopped": True})
