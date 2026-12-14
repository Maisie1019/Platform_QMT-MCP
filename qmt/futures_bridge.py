# coding: utf-8
"""Full-QMT Python 3.6 extension: read-only futures capability verification.

Use futures_bootstrap.py as the model's explicit callback loader. This file
reuses the installed mailbox with isolated configuration and runtime directory.
No orders are dispatched.
Futures order support must follow actual FUTURE account/metadata verification.
"""

import os

PROJECT = "E:/tools/qmt-data-api-mcp/Platform_QMT-MCP"
WORKSPACE = "E:/QuantCode"
_source = WORKSPACE + "/_framework/qmt/qmt_bridge.py"
with open(_source, encoding="utf-8-sig") as _stream:
    exec(compile(_stream.read(), _source, "exec"), globals())

ROOT = PROJECT + "/logs/qis_bridge"
_base_process_request = process_request
_base_poll = poll


def _read_config():
    with open(PROJECT + "/qmt/futures.example.json", encoding="utf-8-sig") as stream:
        settings = json.load(stream)
    local = PROJECT + "/config.futures.local.json"
    if os.path.isfile(local):
        with open(local, encoding="utf-8-sig") as stream:
            settings.update(json.load(stream))
    return settings


def init(ContextInfo):
    global CONFIG
    CONFIG = _read_config()
    _startup("initializing")
    ContextInfo.set_universe(CONFIG["symbols"])
    if _selected_account():
        ContextInfo.set_account(_selected_account())
    ContextInfo.run_time("qis_futures_poll", "2nSecond", "2020-01-01 09:00:00")
    _startup("waiting_for_timer")
    print("QIS FUTURES PROBE v1 | dispatch DISABLED | mailbox=" + ROOT)


def qis_futures_poll(ContextInfo):
    _base_poll(ContextInfo)


def _symbols(symbols):
    if not symbols or not set(symbols).issubset(set(CONFIG["symbols"])):
        raise ValueError("Futures code is outside the explicit probe allowlist")
    for symbol in symbols:
        if not re.match(r"^[A-Za-z]+[0-9]{3,4}\.(SF|DF|ZF|INE|GF)$", symbol):
            raise ValueError("A concrete commodity futures contract is required")


def _snapshot():
    identity = _selected_account()
    if not identity:
        raise ValueError("Bind the FUTURE simulation funds account in Model Trading")
    assets = get_trade_detail_data(identity, "FUTURE", "ACCOUNT")
    if not assets:
        raise ValueError("No FUTURE account returned; market data permission is insufficient")
    rows = [_object_dict(value) for value in assets]
    if any(row.get("m_nBrokerType") != 1 for row in rows):
        raise ValueError("FUTURE query did not verify a futures broker account")
    output = {"assets": rows}
    for category in ("POSITION", "ORDER", "DEAL"):
        values = get_trade_detail_data(identity, "FUTURE", category)
        if values is None:
            raise ValueError("FUTURE " + category + " query failed")
        output[category.lower()] = [_object_dict(value) for value in values]
    return output


def _instrument_detail(context, symbol):
    getter = getattr(context, "get_instrument_detail", None)
    if getter is None:
        getter = getattr(context, "get_instrumentdetail", None)
    if getter is None:
        raise ValueError("No instrument detail API in this QMT runtime")
    return getter(symbol)


def _validate_instrument(symbol, result):
    if not re.match(r"^[A-Za-z]+[0-9]{3,4}\.(SF|DF|ZF|INE|GF)$", symbol):
        raise ValueError("A series code is read-only; it does not identify a dated contract")
    if not isinstance(result, dict) or not result.get("InstrumentID"):
        raise ValueError("No identifiable futures instrument details for " + symbol)
    # Metadata uses exchange names (SHFE/DCE/...) in some QMT versions,
    # while query codes use market abbreviations (SF/DF/...). Preserve raw
    # evidence and normalize only the documented exchange identity.
    markets = {"SF": "SF", "SHFE": "SF", "DF": "DF", "DCE": "DF",
               "ZF": "ZF", "CZCE": "ZF", "INE": "INE", "GF": "GF", "GFEX": "GF"}
    market = markets.get(result.get("ExchangeID"))
    if str(result["InstrumentID"]) + "." + str(market) != symbol:
        raise ValueError("Futures instrument identity mismatch for " + symbol)
    for field in ("VolumeMultiple", "PriceTick"):
        value = result.get(field)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("Missing or invalid " + field + " for " + symbol)
    return result


def _inspection_symbols(symbols):
    """Allow bounded series comparisons without relaxing the strategy allowlist."""
    if not isinstance(symbols, list) or not 1 <= len(symbols) <= 12:
        raise ValueError("Inspect between one and twelve futures codes")
    for symbol in symbols:
        if not isinstance(symbol, str) or not re.match(
                r"^[A-Za-z]+[0-9]{2,4}\.(SF|DF|ZF|INE|GF)$", symbol):
            raise ValueError("Only futures codes may be inspected")


def _quote_check(quote):
    quote = quote if isinstance(quote, dict) else {}
    price = quote.get("lastPrice")
    available = type(price) in (int, float) and math.isfinite(price) and price > 0
    timestamp = quote.get("time")
    seconds = None
    if type(timestamp) in (int, float) and math.isfinite(timestamp):
        seconds = timestamp / 1000.
    else:
        tag = quote.get("timetag")
        if isinstance(tag, str):
            for pattern in ("%Y%m%d %H:%M:%S.%f", "%Y%m%d %H:%M:%S", "%Y%m%d%H%M%S"):
                try:
                    parsed = datetime.datetime.strptime(tag, pattern)
                    seconds = (parsed - datetime.datetime(1970, 1, 1)).total_seconds() - 8 * 3600
                    break
                except ValueError:
                    continue
    age = time.time() - seconds if seconds is not None else None
    limit = CONFIG.get("max_quote_age_seconds", 30)
    fresh = available and age is not None and 0 <= age <= limit
    return {"price_available": available, "fresh": fresh, "age_seconds": age}


def _discover_contracts(context):
    """Report available codes without selecting instruments or granting orders."""
    output = {}
    for sector, product, market in (("大商所", "m", "DF"), ("上期所", "rb", "SF")):
        row = {}
        try:
            codes = context.get_stock_list_in_sector(sector)
            if not isinstance(codes, (list, tuple)):
                raise ValueError("Sector API did not return a contract list")
            pattern = r"^[A-Za-z]+[0-9]{4}\." + market + "$"
            concrete = sorted(set(code for code in codes if isinstance(code, str)
                                  and re.match(pattern, code)
                                  and 1 <= int(code.split('.')[0][-2:]) <= 12))
            row["sector_count"] = len(codes)
            row["monthly_count"] = len(concrete)
            row["sample"] = concrete[:12]
            row["product_contracts"] = [code for code in concrete
                                        if re.match(r"^" + product + r"[0-9]", code)][:24]
        except Exception as error:
            row["sector_error"] = str(error)
        try:
            row["main_contract"] = context.get_main_contract(product + "00." + market)
        except Exception as error:
            row["main_error"] = str(error)
        output[sector] = row
    return output


def process_request(request, context):
    action = request.get("action")
    if action in ("submit", "futures_submit"):
        # The stock dispatch loop is deliberately unreachable from this model.
        # Sharing transport never grants the equity implementation futures powers.
        raise ValueError("Futures bridge is capability-verification only; dispatch disabled")
    if action not in ("futures_probe", "futures_inspect"):
        return _base_process_request(request, context)
    identity = request["id"]
    if not re.match(r"^[A-Za-z0-9_]{1,100}$", identity):
        raise ValueError("Invalid request identity")
    expires = float(request["expires"])
    if not time.time() < expires <= time.time() + 65:
        raise ValueError("Expired request")
    symbols = request["symbols"]
    if action == "futures_probe":
        _symbols(symbols)
    else:
        _inspection_symbols(symbols)
    result = {"quotes": {}, "details": {}, "instrument_errors": {}}
    try:
        if action == "futures_inspect":
            result["quotes"] = context.get_full_tick(symbols) or {}
        else:
            result["quotes"] = _quotes(context, symbols) or {}
    except Exception as error:
        result["quote_error"] = str(error)
    for symbol in symbols:
        try:
            result["details"][symbol] = _instrument_detail(context, symbol)
            _validate_instrument(symbol, result["details"][symbol])
        except Exception as error:
            result["instrument_errors"][symbol] = str(error)
    result["instruments_verified"] = not bool(result["instrument_errors"])
    # A returned last price is weaker evidence than a fresh market snapshot.
    # Neither check grants dispatch or verifies executable depth and expiry.
    result["quote_checks"] = {symbol: _quote_check(result["quotes"].get(symbol)) for symbol in symbols}
    result["quotes_available"] = all(row["price_available"] for row in result["quote_checks"].values())
    result["fresh_quotes_verified"] = all(row["fresh"] for row in result["quote_checks"].values())
    if action == "futures_probe":
        result["discovery"] = _discover_contracts(context)
        try:
            result["account"] = _snapshot()
            result["future_account_verified"] = True
        except Exception as error:
            result["future_account_verified"] = False
            result["account_error"] = str(error)
    result["read_only"] = True
    result["dispatch_enabled"] = False
    return {"id": identity, "state": "ok", "time": time.time(), "data": result}
