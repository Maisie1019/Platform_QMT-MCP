from types import SimpleNamespace

import pytest

from quantqmt import cli


def test_strategy_batch_submission_needs_frozen_acceptance_before_terminal_access(monkeypatch):
    def forbidden(*args):
        raise AssertionError("Unqualified strategy must not access the broker")

    monkeypatch.setattr(cli, "BridgeClient", forbidden)
    with pytest.raises(ValueError, match="run|snapshot|acceptance"):
        cli.broker({}, SimpleNamespace(submit=True, data=None, run=None))


def test_blocked_run_refuses_broker_and_forwards_evidence(monkeypatch):
    from quantqmt import acceptance

    seen = []

    def blocked(run, evidence):
        seen.append((run, evidence))
        return {"eligible": False}

    def forbidden(*args):
        raise AssertionError("Blocked acceptance must not access the broker")

    monkeypatch.setattr(acceptance, "evaluate_run", blocked)
    monkeypatch.setattr(cli, "BridgeClient", forbidden)
    with pytest.raises(ValueError, match="acceptance is blocked"):
        cli.broker({}, SimpleNamespace(submit=True, run="frozen", data="sealed", evidence="review"))
    assert seen == [("frozen", "review")]
