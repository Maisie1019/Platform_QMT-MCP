import pytest

from _framework.qmt.broker_validation import reconcile_orders, validation_order


def test_validation_order_is_one_lot_and_checks_fresh_quote_and_cash():
    config = {
        "symbols": ["510300.SH"],
        "max_quote_age_seconds": 60,
        "max_order_value": 1000,
        "slippage": 0.0005,
        "commission": 0.0003,
        "min_commission": 5,
    }
    order = validation_order(config, "510300.SH", {"time": 99000, "lastPrice": 3}, 1000, now=100)
    assert order == {"symbol": "510300.SH", "side": "BUY", "quantity": 100, "price": 3.002}
    with pytest.raises(ValueError, match="cash"):
        validation_order(config, "510300.SH", {"time": 99000, "lastPrice": 3}, 300, now=100)
    with pytest.raises(ValueError, match="quote"):
        validation_order(config, "510300.SH", {"time": 1, "lastPrice": 3}, 1000, now=100)
    with pytest.raises(ValueError, match="allowlist"):
        validation_order(config, "000001.SZ", {}, 1000, now=100)


def request():
    return {
        "id": "check_unique",
        "action": "submit",
        "account": "FAKE_SIM",
        "orders": [{"symbol": "510300.SH", "side": "BUY", "quantity": 100, "price": 3}],
    }


def record(**kwargs):
    return {
        "m_strRemark": "check_unique_0",
        "m_strInstrumentID": "510300",
        "m_strExchangeID": "SH",
        "m_strOrderSysID": "orderA",
        **kwargs,
    }


def test_order_status_filled_without_deals_is_not_confirmed_fill():
    snapshot = {"orders": [record(m_nOrderStatus=56)], "deals": []}
    result = reconcile_orders(request(), {"state": "submitted"}, snapshot)
    assert result["state"] == "awaiting_deals"
    assert result["orders"][0]["filled_quantity"] == 0


def test_reconciliation_matches_broker_ids_and_deduplicates_deals():
    trade = record(m_strRemark="", m_strTradeID="trade1", m_nVolume=100)
    unrelated = record(
        m_strRemark="other", m_strOrderSysID="other", m_strTradeID="other", m_nVolume=1000
    )
    snapshot = {"orders": [record(m_nOrderStatus=56)], "deals": [trade, trade.copy(), unrelated]}
    result = reconcile_orders(request(), {"state": "submitted"}, snapshot)
    assert result["state"] == "filled"
    assert result["orders"][0]["filled_quantity"] == 100
    assert len(result["orders"][0]["deals"]) == 1


def test_reconciliation_preserves_uncertain_dispatch_with_partial_fill():
    snapshot = {
        "orders": [record(m_nOrderStatus=51)],
        "deals": [record(m_strTradeID="partial", m_nVolume=50)],
    }
    result = reconcile_orders(request(), {"state": "uncertain"}, snapshot)
    assert result["state"] == "partially_filled"
    assert result["dispatch_state"] == "uncertain"


def test_missing_broker_reply_or_rejected_order_is_never_called_filled():
    result = reconcile_orders(request(), {"state": "submitted"}, {"orders": [], "deals": []})
    assert result["state"] == "awaiting_broker"
    rejected = {"orders": [record(m_nOrderStatus=57)], "deals": []}
    assert reconcile_orders(request(), {"state": "submitted"}, rejected)["state"] == "rejected"


def test_overfill_is_reported_as_inconsistent():
    snapshot = {
        "orders": [record(m_nOrderStatus=56)],
        "deals": [record(m_strTradeID="over", m_nVolume=200)],
    }
    assert reconcile_orders(request(), {"state": "submitted"}, snapshot)["state"] == "inconsistent"


def test_cli_validation_requires_configured_sim_account_before_connecting(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from _framework.qmt import cli

    def forbidden(*args):
        raise AssertionError("Must not query or submit with no configured simulation account")

    monkeypatch.setattr(cli, "BridgeClient", forbidden)
    with pytest.raises(ValueError, match="configure-sim"):
        cli.broker_test(
            {"broker_enabled": False, "simulation_account": ""},
            SimpleNamespace(submit=True, symbol=None),
        )


def test_cli_validation_preview_then_submit_and_reconcile(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import pandas as pd

    from _framework.qmt import cli
    from _framework.qmt.connection import atomic_json, runtime_dir

    cfg = {
        "workspace": str(tmp_path),
        "broker_enabled": True,
        "simulation_account": "FAKE_SIM",
        "name": "acceptance",
        "symbols": ["510300.SH"],
        "max_quote_age_seconds": 60,
        "max_order_value": 1000,
        "slippage": 0.0005,
        "commission": 0.0003,
        "min_commission": 5,
    }
    sent = []
    snapshot = {"cash": 1000, "positions": [], "orders": [], "deals": []}

    class Client:
        def __init__(self, config):
            pass

        def health(self):
            return {"ready": True, "model_bound": True, "simulation_runtime": True}

        def quotes(self, symbols):
            return {"510300.SH": {"lastPrice": 3, "time": (cli.time.time() - 1) * 1000}}

        def account(self):
            return snapshot

        def request(self, action, request_id=None, **payload):
            sent.append(payload)
            atomic_json(
                runtime_dir(cfg) / "requests" / (request_id + ".json"),
                {"id": request_id, "action": action, **payload},
            )
            response = {"id": request_id, "state": "submitted"}
            atomic_json(runtime_dir(cfg) / "responses" / (request_id + ".json"), response)
            return response

    monkeypatch.setattr(cli, "BridgeClient", Client)
    monkeypatch.setattr(cli, "session_open", lambda: True)
    monkeypatch.setattr(cli, "now", lambda: pd.Timestamp("2026-10-22 10:00:00", tz="Asia/Shanghai"))
    output = []
    monkeypatch.setattr(cli, "show", output.append)
    args = SimpleNamespace(submit=False, symbol=None, request_id=None)
    cli.broker_test(cfg, args)
    assert not sent and output[-1]["orders"][0]["quantity"] == 100
    args.submit = True
    cli.broker_test(cfg, args)
    cli.broker_test(cfg, args)
    assert len(sent) == 1
    identity = output[-1]["id"]
    snapshot["orders"] = [record(m_strRemark=identity[-48:] + "_0", m_nOrderStatus=56)]
    snapshot["deals"] = [
        record(m_strRemark=identity[-48:] + "_0", m_strTradeID="trade_live_stub", m_nVolume=100)
    ]
    cli.reconcile(cfg, args)
    assert output[-1]["state"] == "filled"
    saved = runtime_dir(cfg) / "reconciliations" / (identity + ".json")
    assert json.loads(saved.read_text())["orders"][0]["filled_quantity"] == 100


def test_reconciliation_does_not_match_reused_broker_id_from_another_day():
    import datetime

    req = request()
    req["created"] = datetime.datetime(2026, 10, 22, tzinfo=datetime.UTC).timestamp()
    snapshot = {
        "orders": [record(m_nOrderStatus=56)],
        "deals": [
            record(m_strRemark="", m_strTradeID="old", m_strTradeDate="20261021", m_nVolume=100)
        ],
    }
    result = reconcile_orders(req, {"state": "submitted"}, snapshot)
    assert result["state"] == "awaiting_deals"
