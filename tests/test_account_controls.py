import pandas as pd
import pytest

from quantqmt.engine import Portfolio
from quantqmt.storage import PaperStore


def test_dividend_receivable_preserves_nav_until_payment():
    account = Portfolio(100, {"510300.SH": 100}, {"510300.SH": 100})
    event = {
        "id": "div1",
        "symbol": "510300.SH",
        "record_date": "2024-01-02",
        "ex_date": "2024-01-03",
        "payment_date": "2024-01-04",
        "cash_per_share": 0.1,
    }
    account.corporate_actions([event], "2024-01-02", "close")
    account.corporate_actions([event], "2024-01-03", "open")
    assert account.cash == 100
    assert account.equity({"510300.SH": 2.9}) == pytest.approx(400)
    account.corporate_actions([event], "2024-01-04", "open")
    assert account.cash == 110
    assert account.equity({"510300.SH": 2.9}) == pytest.approx(400)
    account.corporate_actions([event], "2024-01-04", "open")
    assert account.cash == 110


def test_paper_mark_persists_loss_halt_and_reconciles_after_restart(tmp_path):
    path = tmp_path / "paper.sqlite"
    store = PaperStore(path, 10000)
    store.rebalance(
        "2024-01-02", {"510300.SH": 0.9}, {"510300.SH": 3}, commission=0, min_commission=0
    )
    store.mark("2024-01-02", {"510300.SH": 3}, "2024-01-02T15:00:00+08:00", final=True)
    result = store.mark(
        "2024-01-03",
        {"510300.SH": 2},
        "2024-01-03T15:00:00+08:00",
        final=True,
        limits={"max_daily_loss": 0.05, "max_drawdown": 0.1},
    )
    assert result["equity"] == pytest.approx(7000)
    reopened = PaperStore(path, 10000)
    assert reopened.status()["halted"]
    with pytest.raises(ValueError, match="halt"):
        reopened.rebalance("2024-01-04", {"510300.SH": 0.9}, {"510300.SH": 2})


def test_close_mark_rejects_intraday_or_wrong_day_timestamp(tmp_path):
    store = PaperStore(tmp_path / "paper.sqlite", 10000)
    with pytest.raises(ValueError, match="close|date|time"):
        store.mark("2024-01-02", {}, "2024-01-02T10:00:00+08:00", final=True)


def test_restart_can_reuse_yesterdays_final_mark_after_a_new_day_started(tmp_path):
    store = PaperStore(tmp_path / "paper.sqlite", 10000)
    previous = store.mark("2024-01-02", {}, "2024-01-02T15:00:00+08:00", final=True)
    store.mark("2024-01-03", {}, "2024-01-03T09:30:00+08:00")
    assert store.mark("2024-01-02", {}, "2024-01-02T15:00:00+08:00", final=True) == previous


def test_future_weight_dates_are_not_silently_discarded():
    from quantqmt.market import completed_weights

    class BadStrategy:
        def generate_weights(self, returns):
            return pd.DataFrame(
                0.5, index=returns.index + pd.Timedelta(days=10), columns=returns.columns
            )

    prices = pd.DataFrame(
        {"510300.SH": [3, 3.1, 3.2]}, index=pd.date_range("2024-01-02", periods=3)
    )
    with pytest.raises(ValueError, match="date|future|contract"):
        completed_weights(BadStrategy(), prices)


def test_live_paper_partial_quote_fill_debits_spread_and_slippage_once(tmp_path):
    store = PaperStore(tmp_path / "paper.sqlite", 10000)
    result = store.rebalance(
        "2024-01-02",
        {"510300.SH": 0.09},
        {"510300.SH": 3},
        commission=0,
        min_commission=5,
        slippage=0.001,
        max_participation=0.5,
        quotes={"510300.SH": {"askPrice": [3.1], "bidPrice": [3], "askVol": [2], "bidVol": [2]}},
    )
    assert result["fills"][0]["quantity"] == 100
    assert result["unfilled"][0]["quantity"] == 200
    assert store.load().cash == pytest.approx(10000 - 310 - 5 - 0.31)
