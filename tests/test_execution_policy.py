import pytest

from quantqmt.execution import reference_prices


def quote(stamp):
    import pandas as pd

    return {
        "510300.SH": {
            "time": pd.Timestamp(stamp).timestamp() * 1000,
            "lastPrice": 3.02,
            "open": 3,
            "bidPrice": [3.01],
            "askPrice": [3.02],
        }
    }


def test_open_reference_uses_observed_open_but_rejects_late_execution():
    assert reference_prices(quote("2024-01-03T09:30:15+08:00"), "session_open_reference") == {
        "510300.SH": 3
    }
    with pytest.raises(ValueError, match="late"):
        reference_prices(quote("2024-01-03T09:35:00+08:00"), "session_open_reference")


def test_missing_or_crossed_executable_levels_are_rejected():
    value = quote("2024-01-03T09:30:15+08:00")
    value["510300.SH"]["bidPrice"] = [4]
    with pytest.raises(ValueError, match="quote"):
        reference_prices(value, "session_open_reference")
