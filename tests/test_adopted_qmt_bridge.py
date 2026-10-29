import importlib.util
import time
from pathlib import Path
from types import SimpleNamespace

from _framework.qmt.engine import Portfolio
from _framework.qmt.storage import PaperStore


def bridge_module():
    path = Path(__file__).parents[1] / "qmt" / "etf_bridge.py"
    spec = importlib.util.spec_from_file_location("test_bridge", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_paper_rebalance_is_atomic_and_idempotent(tmp_path):
    store = PaperStore(tmp_path / "paper.sqlite", 10000)
    assert store.rebalance(
        "2024-01-02", {"510300.SH": 0.1}, {"510300.SH": 3}, commission=0, min_commission=0
    )
    before = store.load()
    assert before.positions["510300.SH"] == 300
    assert store.rebalance("2024-01-02", {"510300.SH": 0.1}, {"510300.SH": 3}, commission=0, min_commission=0) is None
    assert PaperStore(tmp_path / "paper.sqlite", 10000).load().cash == before.cash


def test_bridge_orders_deduplicate_and_keep_uncertain_after_crash(tmp_path):
    b = bridge_module()
    b.ROOT = str(tmp_path)
    b.CONFIG = {
        "symbols": ["510300.SH"],
        "broker_enabled": True,
        "simulation_account": "test_sim",
        "max_order_value": 1000,
        "qmt_install": "D:/国金QMT交易端模拟",
    }
    b.account = "test_sim"
    b._session_open = lambda: True
    b._runtime_verified = lambda: True
    b._snapshot = lambda: {"cash": 10000, "positions": [], "orders": [], "deals": []}
    b._quotes = lambda C, symbols: {"510300.SH": {"lastPrice": 3, "time": (time.time() - 1) * 1000}}
    b.get_trade_detail_data = lambda *args: []
    sent = []
    b.passorder = lambda *args: sent.append(args)
    order = {"symbol": "510300.SH", "side": "BUY", "quantity": 100, "price": 3}
    request = {
        "id": "same_signal",
        "action": "submit",
        "expires": time.time() + 30,
        "orders": [order],
        "account": "test_sim",
    }
    assert b.process_request(request, SimpleNamespace())["state"] == "submitted"
    assert b.process_request(request, SimpleNamespace())["state"] == "submitted"
    assert len(sent) == 1
    # A new process must use the same persisted dedup ledger.
    assert b.process_request(request, SimpleNamespace())["state"] == "submitted"
    request["id"] = "uncertain_signal"

    def crash(*args):
        raise RuntimeError("connection broke after dispatch")

    b.passorder = crash
    result = b.process_request(request, SimpleNamespace())
    assert result["state"] == "uncertain"
    b.passorder = lambda *args: sent.append(args)
    assert b.process_request(request, SimpleNamespace())["state"] == "uncertain"
    assert len(sent) == 1


def test_bridge_rejects_expired_or_wrong_account_or_non_etf(tmp_path):
    b = bridge_module()
    b.ROOT = str(tmp_path)
    b.CONFIG = {
        "symbols": ["510300.SH"],
        "broker_enabled": True,
        "simulation_account": "test_sim",
        "max_order_value": 1000,
    }
    b.account = "test_sim"
    b._session_open = lambda: True
    b._runtime_verified = lambda: True
    b._snapshot = lambda: {"cash": 10000, "positions": [], "orders": [], "deals": []}
    b._quotes = lambda C, symbols: {"510300.SH": {"lastPrice": 3, "time": (time.time() - 1) * 1000}}
    req = {
        "id": "expired",
        "action": "submit",
        "expires": time.time() - 1,
        "account": "test_sim",
        "orders": [],
    }
    assert b.process_request(req, None)["state"] == "rejected"
    req.update(id="wrong_account", expires=time.time() + 30, account="real_account")
    assert b.process_request(req, None)["state"] == "rejected"
    req.update(
        id="wrong_symbol",
        account="test_sim",
        orders=[{"symbol": "600000.SH", "side": "BUY", "quantity": 100, "price": 3}],
    )
    assert b.process_request(req, None)["state"] == "rejected"


def test_broker_does_not_spend_unfilled_sells():
    from _framework.qmt.engine import plan_orders

    p = Portfolio(0, {"510300.SH": 1000}, {"510300.SH": 1000})
    orders = plan_orders(
        {"510500.SH": 1}, {"510300.SH": 3, "510500.SH": 6}, p, use_sale_proceeds=False
    )
    assert [o["side"] for o in orders] == ["SELL"]


def test_bridge_poll_advances_past_completed_requests_and_poison_file(tmp_path):
    import json

    b = bridge_module()
    b.ROOT = str(tmp_path)
    b._read_config = lambda: {"symbols": ["510300.SH"]}
    b._runtime_verified = lambda: False
    inbox, outbox = tmp_path / "requests", tmp_path / "responses"
    inbox.mkdir()
    outbox.mkdir()
    for i in range(25):
        name = f"a{i:02d}.json"
        (inbox / name).write_text("{}")
        (outbox / name).write_text("{}")
    (inbox / "bad.json").write_text("broken json")
    request = {
        "id": "new_quote",
        "action": "quotes",
        "symbols": ["510300.SH"],
        "expires": time.time() + 30,
    }
    (inbox / "new_quote.json").write_text(json.dumps(request))
    context = SimpleNamespace(get_full_tick=lambda symbols: {"510300.SH": {"lastPrice": 3}})
    b.poll(context)
    assert json.loads((outbox / "bad.json").read_text())["state"] == "rejected"
    response = json.loads((outbox / "new_quote.json").read_text())
    assert response["data"]["510300.SH"]["lastPrice"] == 3


def test_history_client_crosses_real_file_mailbox(tmp_path):
    import threading

    import pandas as pd

    from _framework.qmt.connection import BridgeClient, atomic_json, runtime_dir

    config = {"workspace": str(tmp_path), "request_timeout": 5, "symbols": ["510300.SH"]}
    client = BridgeClient(config)
    b = bridge_module()
    b.ROOT = str(runtime_dir(config))
    b._read_config = lambda: config
    b._runtime_verified = lambda: False
    raw = pd.DataFrame(
        {
            "open": [3],
            "high": [3.1],
            "low": [2.9],
            "close": [3.05],
            "volume": [100],
            "amount": [30500],
        },
        index=["20240102000000"],
    )
    context = SimpleNamespace(get_market_data_ex=lambda *args, **kwargs: {"510300.SH": raw})
    atomic_json(runtime_dir(config) / "heartbeat.json", {"time": time.time()})
    stopped = threading.Event()

    def serve():
        while not stopped.is_set():
            b.poll(context)
            stopped.wait(0.02)

    thread = threading.Thread(target=serve)
    thread.start()
    try:
        bars = client.history(["510300.SH"], "2024-01-02", "2024-01-02")
        assert bars["510300.SH"].iloc[0]["close"] == 3.05
        assert str(bars["510300.SH"].index[0].date()) == "2024-01-02"
    finally:
        stopped.set()
        thread.join(timeout=2)
    assert not thread.is_alive()


def test_bridge_preserves_python36_syntax():
    import ast

    path = Path(__file__).parents[1] / "qmt" / "etf_bridge.py"
    ast.parse(path.read_text(encoding="utf-8-sig"), feature_version=(3, 6))


def test_existing_data_loader_accepts_qmt_without_touching_real_cache(tmp_path, monkeypatch):
    import pandas as pd

    from _framework.qmt import connection
    from _framework.utils import data_cache, data_loader

    raw = pd.DataFrame(
        {"open": [3], "close": [3], "high": [3], "low": [3], "volume": [1]},
        index=pd.DatetimeIndex(["2024-01-02"], name="date"),
    )
    client = SimpleNamespace(history=lambda *args: {"510300.SH": raw})
    monkeypatch.setattr(connection, "data_client", lambda config: client)
    monkeypatch.setattr(data_cache, "DATA_ROOT", tmp_path)
    result = data_loader.get_price_data("510300.SH", "2024-01-02", "2024-01-03", source="qmt")
    assert result.iloc[0]["close"] == 3
    assert list(tmp_path.rglob("*.parquet"))


def test_online_signal_rejects_history_missing_latest_completed_session(monkeypatch):
    import pandas as pd
    import pytest

    from _framework.qmt import cli

    monkeypatch.setattr(cli, "now", lambda: pd.Timestamp("2024-01-05 10:00:00", tz="Asia/Shanghai"))
    old = pd.DataFrame({"close": [3, 3.1]}, index=pd.to_datetime(["2024-01-02", "2024-01-03"]))
    client = SimpleNamespace(
        history=lambda *args: {"510300.SH": old},
        previous_session=lambda end: pd.Timestamp("2024-01-04"),
        quotes=lambda symbols: {"510300.SH": {"lastPrice": 3, "time": (time.time() - 1) * 1000}},
    )
    config = {
        "symbols": ["510300.SH"],
        "start": "2024-01-01",
        "name": "freshness_test",
        "max_quote_age_seconds": 60,
        "strategy_factory": "_framework.qmt.strategies:create_strategy",
    }
    with pytest.raises(ValueError, match="latest completed session"):
        cli.live_inputs(config, client)


def test_bridge_loads_without_sqlite_and_starts_timer_service(tmp_path, monkeypatch):
    import builtins
    import json

    real_import = builtins.__import__

    def qmt_import(name, *args, **kwargs):
        if name == "sqlite3":
            raise ModuleNotFoundError("No module named 'sqlite3'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", qmt_import)
    b = bridge_module()
    b.ROOT = str(tmp_path)
    b._read_config = lambda: {"symbols": ["510300.SH"]}
    callbacks = []
    b.init(
        SimpleNamespace(
            set_universe=lambda symbols: None, run_time=lambda *args: callbacks.append(args)
        )
    )
    assert callbacks[0][0] == "poll"
    startup = json.loads((tmp_path / "startup.json").read_text())
    assert startup["stage"] == "waiting_for_timer"
    assert not (tmp_path / "heartbeat.json").exists()
    b.poll(SimpleNamespace())
    assert json.loads((tmp_path / "heartbeat.json").read_text())["time"] > 0


def test_bridge_init_error_is_visible_to_doctor(tmp_path):
    import pytest

    from _framework.qmt.connection import BridgeClient

    b = bridge_module()
    config = {"workspace": str(tmp_path), "symbols": ["510300.SH"]}
    client = BridgeClient(config)
    b.ROOT = str(client.root)
    b._read_config = lambda: config

    def broken_timer(*args):
        raise RuntimeError("timer registration failed")

    with pytest.raises(RuntimeError, match="timer registration failed"):
        b.init(SimpleNamespace(set_universe=lambda symbols: None, run_time=broken_timer))
    health = client.health()
    assert health["ready"] is False
    assert "timer registration failed" in health["startup"]["error"]


def test_bridge_does_not_discard_legacy_dedup_ledger(tmp_path):
    import pytest

    b = bridge_module()
    b.ROOT = str(tmp_path)
    (tmp_path / "bridge.sqlite").write_bytes(b"legacy ledger")
    with pytest.raises(RuntimeError, match="legacy"):
        b.process_request({"id": "must_not_send"}, None)


def test_bridge_cross_model_lock_runs_same_request_once(tmp_path):
    import concurrent.futures

    calls = []

    def execute():
        b = bridge_module()
        b.ROOT = str(tmp_path)
        b.CONFIG = {"symbols": ["510300.SH"]}

        def quote(*args):
            calls.append("queried")
            time.sleep(0.1)
            return {"510300.SH": {"lastPrice": 3}}

        b._quotes = quote
        return b.process_request(
            {
                "id": "same",
                "action": "quotes",
                "symbols": ["510300.SH"],
                "expires": time.time() + 30,
            },
            None,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: execute(), range(2)))
    assert results[0] == results[1]
    assert calls == ["queried"]


def test_bridge_crash_after_durable_intent_is_not_retried(tmp_path):
    import json

    import pytest

    b = bridge_module()
    b.ROOT = str(tmp_path)
    b._validate_orders = lambda *args: None

    def crash(*args):
        persisted = json.loads((tmp_path / "bridge_ledger.json").read_text())
        assert persisted["interrupted"]["state"] == "uncertain"
        raise SystemExit("abrupt model exit")

    b.passorder = crash
    req = {
        "id": "interrupted",
        "action": "submit",
        "expires": time.time() + 30,
        "account": "FAKE",
        "orders": [{"symbol": "510300.SH", "side": "BUY", "price": 3, "quantity": 100}],
    }
    with pytest.raises(SystemExit):
        b.process_request(req, None)
    restarted = bridge_module()
    restarted.ROOT = str(tmp_path)
    assert restarted.process_request(req, None)["state"] == "uncertain"
    req["id"] = "different_id"
    assert "uncertain broker submission" in restarted.process_request(req, None)["error"]


def test_bootstrap_reports_loaded_before_qmt_calls_init(tmp_path, capsys):
    import json

    source_root = Path(__file__).parents[1] / "qmt"
    target_root = tmp_path / "_framework/qmt"
    target_root.mkdir(parents=True)
    bridge_text = Path('E:/tools/Platform_QMT_AI_MCP/Platform_QMT-MCP/qmt/etf_bridge.py').read_text(encoding="utf-8-sig")
    (target_root / "qmt_bridge.py").write_text(
        bridge_text.replace("E:/quantcode", tmp_path.as_posix()), encoding="utf-8"
    )
    text = Path("E:/quantcode/_framework/qmt/qmt_bootstrap.py").read_text(encoding="utf-8-sig")
    text = text.replace("E:/quantcode", tmp_path.as_posix())
    namespace = {}
    exec(compile(text, "qmt_bootstrap.py", "exec"), namespace)
    logs = tmp_path / "_framework/logs/qmt"
    assert json.loads((logs / "startup.json").read_text())["stage"] == "loaded"
    assert "20261022.2" in capsys.readouterr().out
    assert not (logs / "heartbeat.json").exists()
    assert callable(namespace["init"])


def test_doctor_distinguishes_loaded_script_from_initialized_model(tmp_path):
    from _framework.qmt.connection import BridgeClient, atomic_json

    client = BridgeClient({"workspace": str(tmp_path)})
    atomic_json(client.root / "startup.json", {"stage": "loaded", "time": time.time()})
    health = client.health()
    assert health["ready"] is False
    assert "init" in health["reason"]


def test_history_uses_qmt_raw_api_without_embedded_pandas():
    b = bridge_module()
    b.CONFIG = {"symbols": ["510300.SH"]}
    req = {"symbols": ["510300.SH"], "start": "20240102", "end": "20240102"}
    fields = ["stime", "open", "high", "low", "close", "volume", "amount"]
    values = ["20240102000000", 3, 3.1, 2.9, 3.05, 100, 30500]
    called = []

    def pandas_api(*args, **kwargs):
        raise ModuleNotFoundError("No module named 'pandas'")

    for raw in (
        [values],
        [dict(zip(fields, values, strict=True))],
        {k: [v] for k, v in zip(fields, values, strict=True)},
    ):

        def raw_api(*args, _raw=raw, **kwargs):
            called.append(kwargs)
            return {"510300.SH": _raw}

        result = b._history(
            SimpleNamespace(get_market_data_ex=pandas_api, get_market_data_ex_ori=raw_api), req
        )
        assert result["510300.SH"] == [
            {
                "date": "20240102",
                "open": 3,
                "high": 3.1,
                "low": 2.9,
                "close": 3.05,
                "volume": 100,
                "amount": 30500,
            }
        ]
    assert len(called) == 3
    assert all(call["subscribe"] is False and call["fill_data"] is False for call in called)


def test_raw_history_rejects_misaligned_columns():
    import pytest

    b = bridge_module()
    b.CONFIG = {"symbols": ["510300.SH"]}
    context = SimpleNamespace(
        get_market_data_ex_ori=lambda *args, **kwargs: {
            "510300.SH": {"stime": ["20240102"], "open": []}
        }
    )
    with pytest.raises(ValueError, match="columns"):
        b._history(context, {"symbols": ["510300.SH"], "start": "20240102", "end": "20240102"})
