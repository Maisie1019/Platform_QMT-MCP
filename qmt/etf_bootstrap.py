"""Paste this WHOLE loader in a full-QMT ETF model; explicit Python 3.6 callbacks."""

_etf_path = "E:/tools/Platform_QMT_AI_MCP/Platform_QMT-MCP/qmt/etf_bridge.py"
_etf_runtime = {"__name__": "quantqmt_etf_runtime", "__file__": _etf_path}
with open(_etf_path, encoding="utf-8-sig") as _etf_file:
    exec(compile(_etf_file.read(), _etf_path, "exec"), _etf_runtime)


def _etf_sync():
    _etf_runtime["account"] = globals().get("account", "")
    for name in ("get_trade_detail_data", "download_history_data", "passorder"):
        if name in globals():
            _etf_runtime[name] = globals()[name]


def init(ContextInfo):
    _etf_sync()
    _etf_runtime["init"](ContextInfo)


def poll(ContextInfo):
    _etf_sync()
    _etf_runtime["poll"](ContextInfo)


def handlebar(ContextInfo):
    pass


def stop(ContextInfo):
    _etf_runtime["stop"](ContextInfo)
