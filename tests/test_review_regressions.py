"""Independent review regressions; synthetic data only, with no terminal I/O."""

import importlib
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
storage = importlib.import_module("quantqmt.storage")
connection = importlib.import_module("quantqmt.connection")
market = importlib.import_module("quantqmt.market")
provenance = importlib.import_module("quantqmt.provenance")
acceptance = importlib.import_module("quantqmt.acceptance")
broker_validation = importlib.import_module("quantqmt.broker_validation")

SYMBOL = "510300.SH"


def test_later_utc_mark_is_compared_as_an_instant_not_as_text(tmp_path):
    store = storage.PaperStore(tmp_path / "paper.sqlite", 10000)
    store.mark("2024-01-02", {}, "2024-01-02T15:00:00+08:00", final=False)

    result = store.mark("2024-01-02", {}, "2024-01-02T08:00:00+00:00", final=True)

    assert pd.Timestamp(result["observed_at"]) == pd.Timestamp("2024-01-02T16:00:00+08:00")


def test_final_close_mark_cannot_be_downgraded_by_a_later_nonfinal_mark(tmp_path):
    store = storage.PaperStore(tmp_path / "paper.sqlite", 10000)
    store.mark("2024-01-02", {}, "2024-01-02T15:00:00+08:00", final=True)

    try:
        store.mark("2024-01-02", {}, "2024-01-02T15:01:00+08:00", final=False)
    except ValueError:
        pass  # Rejecting the overwrite is also a valid preservation policy.

    assert store.status()["marks"][-1]["final"] is True


def test_overwriting_a_daily_mark_does_not_erase_the_observed_equity_peak(tmp_path):
    store = storage.PaperStore(tmp_path / "paper.sqlite", 10000)
    store.rebalance("2024-01-02", {SYMBOL: 0.9}, {SYMBOL: 3}, commission=0, min_commission=0)
    store.mark("2024-01-02", {SYMBOL: 4}, "2024-01-02T10:00:00+08:00")
    store.mark("2024-01-02", {SYMBOL: 3}, "2024-01-02T15:00:00+08:00", final=True)
    limits = {
        "max_daily_loss": 0.2,
        "max_drawdown": 0.2,
        "max_position_weight": 1,
        "max_daily_turnover": 2,
    }

    result = store.mark(
        "2024-01-03", {SYMBOL: 2.9}, "2024-01-03T15:00:00+08:00", final=True, limits=limits
    )

    assert result["halt_reason"] == "drawdown"
    assert storage.PaperStore(store.path, 10000).status()["halted"]


class UnusedStrategy:
    """A source identity only; evaluate_run must never execute this strategy."""


def synthetic_run(tmp_path, *, phantom_position=False):
    dates = ["2024-01-02", "2024-01-03", "2024-01-04"]
    bars = market.normalize_bars(
        pd.DataFrame(
            {
                "date": dates,
                "open": 3,
                "high": 3,
                "low": 3,
                "close": 3,
                "volume": 10000,
            }
        ),
        SYMBOL,
    )
    snapshot = connection.save_history(
        {"workspace": str(tmp_path)},
        {SYMBOL: bars},
        dates[0],
        dates[-1],
        "SYNTHETIC_REVIEW",
        trading_dates=dates,
    )
    source = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    folder = tmp_path / "run"
    folder.mkdir()
    config = {
        "initial_cash": 10000,
        "symbols": [SYMBOL],
        "risk_limits": {
            "max_position_weight": 1,
            "max_daily_loss": 0.1,
            "max_drawdown": 0.2,
            "max_daily_turnover": 2,
        },
    }
    identity = provenance.run_identity(config, UnusedStrategy(), source)
    summary = {"source": source, "config": config, "run_identity": identity["identity"]}
    (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    positions = [{}, {}, {SYMBOL: 100} if phantom_position else {}]
    pd.DataFrame(
        {
            "date": dates,
            "cash": [10000] * 3,
            "equity": [10000, 10000, 10300 if phantom_position else 10000],
            "positions": [json.dumps(p) for p in positions],
            "marks": [json.dumps({SYMBOL: 3})] * 3,
            "receivables": [0] * 3,
            "action_cashflow": [0] * 3,
        }
    ).to_csv(folder / "equity.csv", index=False)
    pd.DataFrame(
        columns=["date", "symbol", "side", "quantity", "price", "fee", "slippage_cost"]
    ).to_csv(folder / "fills.csv", index=False)
    identity["artifacts"] = {p.name: provenance.file_hash(p) for p in folder.iterdir()}
    (folder / "manifest.json").write_text(json.dumps(identity), encoding="utf-8")
    return folder


def test_missing_execution_contract_cannot_pass_window_consistency(tmp_path):
    result = acceptance.evaluate_run(synthetic_run(tmp_path))

    assert result["checks"]["execution_window"]["passed"] is False


def test_accounting_rejects_shares_appearing_without_a_fill_or_corporate_action(tmp_path):
    result = acceptance.evaluate_run(synthetic_run(tmp_path, phantom_position=True))

    assert result["checks"]["accounting"]["passed"] is False


def refresh_artifact_hashes(folder):
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["artifacts"] = {
        p.name: provenance.file_hash(p) for p in folder.iterdir() if p.name != "manifest.json"
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_summary_cannot_claim_another_run_identity_even_with_updated_output_hashes(tmp_path):
    folder = synthetic_run(tmp_path)
    path = folder / "summary.json"
    summary = json.loads(path.read_text(encoding="utf-8"))
    summary["run_identity"] = "another_frozen_run"
    path.write_text(json.dumps(summary), encoding="utf-8")
    refresh_artifact_hashes(folder)

    result = acceptance.evaluate_run(folder)

    assert result["checks"]["run_identity"]["passed"] is False


def test_summary_configuration_must_equal_the_frozen_identity_configuration(tmp_path):
    folder = synthetic_run(tmp_path)
    path = folder / "summary.json"
    summary = json.loads(path.read_text(encoding="utf-8"))
    summary["config"]["initial_cash"] = 20000
    path.write_text(json.dumps(summary), encoding="utf-8")
    refresh_artifact_hashes(folder)

    result = acceptance.evaluate_run(folder)

    assert result["checks"]["config_identity"]["passed"] is False


def test_another_valid_sealed_snapshot_cannot_replace_the_frozen_input(tmp_path):
    folder = synthetic_run(tmp_path)
    summary_path = folder / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    dates = ["2024-01-02", "2024-01-03", "2024-01-04"]
    different_bars = market.normalize_bars(
        pd.DataFrame(
            {
                "date": dates,
                "open": 4,
                "high": 4,
                "low": 4,
                "close": 4,
                "volume": 10000,
            }
        ),
        SYMBOL,
    )
    different_snapshot = connection.save_history(
        {"workspace": str(tmp_path)},
        {SYMBOL: different_bars},
        dates[0],
        dates[-1],
        "SYNTHETIC_REVIEW",
        trading_dates=dates,
    )
    summary["source"] = json.loads(
        (different_snapshot / "manifest.json").read_text(encoding="utf-8")
    )
    summary_path.write_text(json.dumps(summary), encoding="utf-8")
    refresh_artifact_hashes(folder)

    result = acceptance.evaluate_run(folder)

    assert result["checks"]["input_identity"]["passed"] is False


def test_artifact_manifest_must_hash_all_three_essential_consumed_files(tmp_path):
    folder = synthetic_run(tmp_path)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["artifacts"] = {"summary.json": provenance.file_hash(folder / "summary.json")}
    path.write_text(json.dumps(manifest), encoding="utf-8")

    result = acceptance.evaluate_run(folder)

    assert result["checks"]["artifacts"]["passed"] is False


def test_executable_quote_cannot_bypass_notional_and_turnover_risk_caps(tmp_path):
    store = storage.PaperStore(tmp_path / "paper.sqlite", 10000)
    before = store.load()
    limits = {
        "max_position_weight": 0.1,
        "max_daily_loss": 0.1,
        "max_drawdown": 0.2,
        "max_daily_turnover": 0.1,
    }

    with pytest.raises(ValueError, match="(?i)risk|limit|notional|turnover"):
        store.rebalance(
            "2024-01-02",
            {SYMBOL: 0.09},
            {SYMBOL: 3},
            limits=limits,
            commission=0,
            min_commission=0,
            slippage=0,
            max_order_value=1000,
            max_participation=1,
            quotes={
                SYMBOL: {"askPrice": [30], "bidPrice": [3], "askVol": [1000], "bidVol": [1000]}
            },
        )

    assert store.load() == before


def broker_records(account):
    request = {
        "id": "independent_review",
        "account": "SIM_A",
        "orders": [{"symbol": SYMBOL, "side": "BUY", "quantity": 100, "price": 3}],
    }
    record = {
        "m_strRemark": "independent_review_0",
        "m_strInstrumentID": "510300",
        "m_strExchangeID": "SH",
        "m_strOrderSysID": "order1",
    }
    if account is not None:
        record["m_strAccountID"] = account
    snapshot = {
        "orders": [dict(record, m_nOrderStatus=56)],
        "deals": [dict(record, m_strTradeID="deal1", m_nVolume=100)],
    }
    return request, {"state": "submitted"}, snapshot


def test_explicit_wrong_account_deal_cannot_establish_a_broker_fill():
    try:
        result = broker_validation.reconcile_orders(*broker_records("SIM_B"))
    except ValueError:
        return

    assert result["state"] != "filled"
    assert result["orders"][0]["filled_quantity"] == 0


def test_account_scoped_broker_records_may_omit_redundant_account_field():
    result = broker_validation.reconcile_orders(*broker_records(None))

    assert result["state"] == "filled"


def test_paper_observation_rejects_synthetic_cash_marks_without_strategy_runs(tmp_path):
    evidence = importlib.import_module("quantqmt.evidence")
    run = synthetic_run(tmp_path)
    identity = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    dates = pd.bdate_range("2024-01-02", periods=20).strftime("%Y-%m-%d").tolist()
    bars = market.normalize_bars(pd.DataFrame({
        "date": dates, "open": 3, "high": 3, "low": 3, "close": 3, "volume": 10000,
    }), SYMBOL)
    snapshot = connection.save_history(
        {"workspace": str(tmp_path)}, {SYMBOL: bars}, dates[0], dates[-1],
        "SYNTHETIC_REVIEW", trading_dates=dates,
    )

    def entry(path):
        return {"path": str(path.resolve()), "sha256": provenance.file_hash(path)}

    ledger = tmp_path / "cash_only_paper.sqlite"
    store = storage.PaperStore(ledger, 10000)
    store.bind(identity["deployment_identity"])
    for day in dates:
        store.mark(
            day, {SYMBOL: 3}, day + "T15:00:00+08:00", final=True,
            source={"kind": "QMT_completed_daily", "manifest": entry(snapshot / "manifest.json")},
        )
    binding = {"run_identity": identity["identity"],
               "artifact_identity": provenance.fingerprint(identity["artifacts"])}
    drill = tmp_path / "synthetic_drill.json"
    drill.write_text(json.dumps(dict(
        binding, verdict="APPROVE", reviewed_by="synthetic test fixture",
        verified_scenarios=["restart_idempotency", "stale_data_halt", "loss_halt",
                            "disconnect_recovery"],
    )), encoding="utf-8")
    calendar = tmp_path / "synthetic_calendar.json"
    calendar.write_text(json.dumps({"trading_dates": dates}), encoding="utf-8")
    proof = tmp_path / "synthetic_paper_proof.json"
    proof.write_text(json.dumps(dict(
        binding, ledger=entry(ledger), calendar=entry(calendar), incident_drill=entry(drill),
    )), encoding="utf-8")

    with pytest.raises(ValueError):
        evidence.paper_observation(entry(proof), identity)
