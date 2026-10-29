"""Compare full-sample, fresh-prefix and replay-instance strategy weights."""

import numpy as np

from .market import completed_weights


def audit_strategy(factory, prices):
    full = factory().generate_weights(prices.pct_change(fill_method=None).dropna())
    incremental, checked = factory(), 0
    for length in range(2, len(prices) + 1):
        prefix = prices.iloc[:length]
        expected = completed_weights(factory(), prefix)
        actual = full.reindex(prefix.index).ffill().iloc[-1].to_dict()
        replayed = completed_weights(incremental, prefix)
        if set(actual) != set(expected) or not all(
            np.isfinite(actual[s])
            and np.isclose(actual[s], expected[s], atol=1e-12, rtol=1e-10)
            and np.isclose(replayed[s], expected[s], atol=1e-12, rtol=1e-10)
            for s in expected
        ):
            return {
                "passed": False,
                "checked_prefixes": checked,
                "reason": "Full-sample/prefix/replay-instance weights differ",
            }
        checked += 1
    return {
        "passed": checked > 0,
        "checked_prefixes": checked,
        "scope": "Engineering causality/parity only; no OOS efficacy conclusion",
    }
