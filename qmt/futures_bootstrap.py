# coding: utf-8
"""Paste this entire loader into a NEW full-QMT Python model, then click Run."""

print("QIS FUTURES LOADER v2: explicit callbacks, dispatch disabled")

_qis_path = "E:/tools/Platform_QMT_AI_MCP/Platform_QMT-MCP/qmt/futures_bridge.py"
_qis_runtime = {"__name__": "qis_futures_runtime", "__file__": _qis_path}
with open(_qis_path, encoding="utf-8-sig") as _qis_file:
    exec(compile(_qis_file.read(), _qis_path, "exec"), _qis_runtime)


def _qis_sync():
    # QMT injects the bound account and trade APIs into the MODEL namespace.
    # Explicitly copy them into the isolated implementation at each callback.
    _qis_runtime["account"] = globals().get("account", "")
    for name in ("get_trade_detail_data", "download_history_data"):
        if name in globals():
            _qis_runtime[name] = globals()[name]


def init(ContextInfo):
    _qis_sync()
    _qis_runtime["init"](ContextInfo)


def qis_futures_poll(ContextInfo):
    _qis_sync()
    _qis_runtime["qis_futures_poll"](ContextInfo)


def handlebar(ContextInfo):
    pass


def stop(ContextInfo):
    _qis_runtime["stop"](ContextInfo)
