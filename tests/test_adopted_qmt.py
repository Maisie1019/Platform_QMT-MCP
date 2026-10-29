import pandas as pd
import pytest

from _framework.qmt.engine import Portfolio, plan_orders, replay
from _framework.qmt.market import normalize_bars


def test_qmt_daily_epoch_uses_shanghai_date():
    bars = pd.DataFrame(
        {
            "time": [1704124800000],
            "open": [3],
            "high": [3],
            "low": [3],
            "close": [3],
            "volume": [100],
        }
    )
    result = normalize_bars(bars, "510300.SH")
    assert str(result.index[0].date()) == "2024-01-02"


def test_reject_duplicate_and_zero_prices():
    bars = pd.DataFrame(
        {
            "date": ["2024-01-02"] * 2,
            "open": [3, 3],
            "high": [3, 3],
            "low": [3, 3],
            "close": [3, 3],
            "volume": [1, 1],
        }
    )
    with pytest.raises(ValueError):
        normalize_bars(bars, "510300.SH")
    bars = bars.iloc[:1].copy()
    bars["open"] = 0
    with pytest.raises(ValueError):
        normalize_bars(bars, "510300.SH")


def test_no_borrowing_and_round_lots_include_minimum_commission():
    p = Portfolio(1000)
    orders = plan_orders(
        {"510300.SH": 1.0}, {"510300.SH": 3.0}, p, commission=0.0003, min_commission=5
    )
    assert orders[0]["quantity"] == 300
    p.fill(orders, "2024-01-02", commission=0.0003, min_commission=5)
    assert p.cash == 95
    assert p.positions == {"510300.SH": 300}


def test_t_plus_one_and_sell_before_buy():
    p = Portfolio(1000)
    p.fill(
        [{"symbol": "510300.SH", "side": "BUY", "quantity": 100, "price": 3}],
        "2024-01-02",
        commission=0,
        min_commission=0,
    )
    assert plan_orders({"510300.SH": 0}, {"510300.SH": 3}, p) == []
    p.settle("2024-01-03")
    orders = plan_orders({"510300.SH": 0}, {"510300.SH": 3}, p)
    assert orders[0]["side"] == "SELL"


def test_invalid_weight_and_nonfinite_prices_are_rejected():
    for weights, prices in [
        ({"510300.SH": 1.1}, {"510300.SH": 3}),
        ({"510300.SH": float("nan")}, {"510300.SH": 3}),
        ({"510300.SH": 1}, {"510300.SH": float("inf")}),
    ]:
        with pytest.raises(ValueError):
            plan_orders(weights, prices, Portfolio(1000))


def test_replay_only_passes_past_closes_and_executes_next_open():
    from _framework.strategies.base import BaseStrategy, StrategyConfig

    class TrackingStrategy(BaseStrategy):
        def generate_weights(self, returns):
            self.seen.append(returns.index.max())
            return pd.DataFrame(0.5, index=returns.index, columns=returns.columns)

    strategy = TrackingStrategy(StrategyConfig(name="prefix_test"))
    strategy.seen = []
    bars = pd.DataFrame(
        {
            "date": pd.date_range("2024-01-02", periods=5),
            "symbol": "510300.SH",
            "open": [2, 2, 3, 4, 5],
            "high": [2.1, 2.1, 3.1, 4.1, 5.1],
            "low": [1.9, 1.9, 2.9, 3.9, 4.9],
            "close": [2, 2, 3, 4, 5],
            "volume": 10000,
        }
    )
    bars = normalize_bars(bars, "510300.SH")
    result = replay(
        {"510300.SH": bars},
        strategy,
        initial_cash=10000,
        commission=0,
        min_commission=0,
        slippage=0,
    )
    assert result["fills"].iloc[0]["price"] == 3
    assert strategy.seen == list(bars.index[1:-1])
    assert result["equity"].iloc[0]["equity"] == 10000
