import ast
import importlib.util
import time
from pathlib import Path
from types import SimpleNamespace


def bridge(tmp_path):
    path = Path(__file__).resolve().parents[1] / "qmt/etf_bridge.py"
    spec = importlib.util.spec_from_file_location("isolated_etf_bridge", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = str(tmp_path)
    module.CONFIG = {"symbols": ["510300.SH"]}
    return module


def test_calendar_preserves_requested_range_and_metadata_has_no_order_side_effect(tmp_path):
    module = bridge(tmp_path)
    seen = []
    context = SimpleNamespace(
        get_trading_dates=lambda *args: seen.append(args) or ["20240102", "20240103"],
        get_instrument_detail=lambda symbol: {"InstrumentID": "510300", "PriceTick": 0.001},
        get_divid_factors=lambda symbol: {},
    )
    response = module.process_request(
        {
            "id": "calendar",
            "action": "calendar",
            "start": "20240102",
            "end": "20240103",
            "expires": time.time() + 30,
        },
        context,
    )
    assert response["state"] == "ok"
    assert seen == [("510300.SH", "20240102", "20240103", -1, "1d")]
    response = module.process_request(
        {"id": "meta", "action": "metadata", "symbols": ["510300.SH"], "expires": time.time() + 30},
        context,
    )
    assert response["data"]["510300.SH"]["instrument"]["PriceTick"] == 0.001
    assert "passorder" not in vars(module)


def test_explicit_loader_is_python36_compatible_and_syncs_injected_api():
    path = Path(__file__).resolve().parents[1] / "qmt/etf_bootstrap.py"
    source = path.read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 6))
    namespace = {"account": "SYNTHETIC_SIM", "passorder": object()}
    exec(compile(source, str(path), "exec"), namespace)
    namespace["_etf_sync"]()
    assert namespace["_etf_runtime"]["account"] == "SYNTHETIC_SIM"
    assert namespace["_etf_runtime"]["passorder"] is namespace["passorder"]
    assert all(callable(namespace[name]) for name in ("init", "poll", "handlebar", "stop"))
