"""Account/data contracts for the shared daily engine; fixtures never call QMT."""

import importlib
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
connection = importlib.import_module("quantqmt.connection")
engine = importlib.import_module("quantqmt.engine")
market = importlib.import_module("quantqmt.market")
storage = importlib.import_module("quantqmt.storage")

SYMBOL = "510300.SH"


class ConstantWeights:
    def __init__(self, weight=1.0):
        self.weight = weight

    def generate_weights(self, returns):
        return pd.DataFrame(self.weight, index=returns.index, columns=returns.columns)


def constant_bars(volume=100000):
    frame = pd.DataFrame(
        {
            "date": ["2024-01-02", "2024-01-03", "2024-01-04"],
            "open": 3.0,
            "high": 3.0,
            "low": 3.0,
            "close": 3.0,
            "volume": volume,
        }
    )
    return market.normalize_bars(frame, SYMBOL)


def test_slippage_is_separate_from_market_price_and_debited_once():
    result = engine.replay(
        {SYMBOL: constant_bars()},
        ConstantWeights(0.03),
        initial_cash=10000,
        commission=0,
        min_commission=0,
        slippage=0.0005,
    )

    fill = result["fills"].iloc[0]
    assert fill["price"] == 3.0, "A cost assumption must not fabricate a market price"
    assert fill["slippage_cost"] == pytest.approx(fill["quantity"] * 3.0 * 0.0005)
    expected_cash = 10000 - fill["quantity"] * fill["price"] - fill["fee"] - fill["slippage_cost"]
    assert result["equity"].iloc[-1]["cash"] == pytest.approx(expected_cash)
    assert result["equity"].iloc[-1]["equity"] == pytest.approx(10000 - fill["slippage_cost"])


def test_participation_limit_cannot_fill_more_than_available_volume():
    result = engine.replay(
        {SYMBOL: constant_bars(volume=1)},
        ConstantWeights(),
        initial_cash=1000000,
        commission=0,
        min_commission=0,
        slippage=0,
        max_participation=0.1,
        volume_multiplier=100,
    )

    fills = result["fills"]
    filled_quantity = int(fills["quantity"].sum()) if len(fills) else 0
    assert filled_quantity <= 10, "One 100-share volume unit permits at most ten shares at 10%"
    remainder = sum(len(result[key]) for key in ("rejected", "unfilled") if key in result)
    assert remainder > 0, "An order blocked by liquidity needs an observable remainder/rejection"


def saved_history(tmp_path):
    return connection.save_history(
        {"workspace": str(tmp_path)},
        {SYMBOL: constant_bars()},
        "2024-01-02",
        "2024-01-04",
        "SYNTHETIC_CONTRACT_TEST",
    )


def test_history_round_trip_preserves_saved_prices(tmp_path):
    folder = saved_history(tmp_path)
    bars, _ = connection.load_history(folder, [SYMBOL])
    assert bars[SYMBOL]["close"].tolist() == [3.0, 3.0, 3.0]


def test_history_rejects_valid_ohlc_tampering_after_save(tmp_path):
    folder = saved_history(tmp_path)
    path = folder / (SYMBOL + ".csv")
    frame = pd.read_csv(path)
    frame.loc[1, ["open", "high", "low", "close"]] = 4.0
    frame.to_csv(path, index=False, encoding="utf-8-sig")

    with pytest.raises(ValueError, match="(?i)hash|integrity|fingerprint|tamper|content"):
        connection.load_history(folder, [SYMBOL])


def test_history_rejects_dates_outside_manifest_even_when_csv_unchanged(tmp_path):
    folder = saved_history(tmp_path)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    manifest["end"] = "2024-01-03"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="(?i)date|range|bound|manifest|integrity"):
        connection.load_history(folder, [SYMBOL])


def test_same_day_identical_paper_input_is_idempotent_after_reopen(tmp_path):
    path = tmp_path / "paper.sqlite"
    store = storage.PaperStore(path, 10000)
    store.rebalance("2024-01-02", {SYMBOL: 0.1}, {SYMBOL: 3.0}, commission=0, min_commission=0)
    before = store.load()

    reopened = storage.PaperStore(path, 10000)
    result = reopened.rebalance(
        "2024-01-02", {SYMBOL: 0.1}, {SYMBOL: 3.0}, commission=0, min_commission=0
    )
    assert result is None
    assert reopened.load() == before


@pytest.mark.parametrize("changed", ["weights", "marks", "costs"])
def test_same_day_changed_paper_input_is_a_conflict_not_a_silent_noop(tmp_path, changed):
    store = storage.PaperStore(tmp_path / "paper.sqlite", 10000)
    store.rebalance("2024-01-02", {SYMBOL: 0.1}, {SYMBOL: 3.0}, commission=0, min_commission=0)
    before = store.load()
    weights = {SYMBOL: 0.9 if changed == "weights" else 0.1}
    marks = {SYMBOL: 3.1 if changed == "marks" else 3.0}
    commission = 0.0003 if changed == "costs" else 0

    with pytest.raises(ValueError, match="(?i)conflict"):
        store.rebalance("2024-01-02", weights, marks, commission=commission, min_commission=0)
    assert store.load() == before
