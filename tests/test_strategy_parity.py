import pandas as pd

from quantqmt.strategy_audit import audit_strategy


class Constant:
    def generate_weights(self, returns):
        return pd.DataFrame(0.5, index=returns.index, columns=returns.columns)


class FullSampleLeak:
    def generate_weights(self, returns):
        return pd.DataFrame(
            float(returns.mean().iloc[0]), index=returns.index, columns=returns.columns
        )


def test_prefix_audit_accepts_pure_strategy_and_rejects_full_sample_dependence():
    prices = pd.DataFrame(
        {"510300.SH": [3, 3.1, 3.3, 3.25, 3.4]}, index=pd.bdate_range("2024-01-02", periods=5)
    )
    assert audit_strategy(Constant, prices)["passed"]
    assert not audit_strategy(FullSampleLeak, prices)["passed"]
