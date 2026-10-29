"""A prelive gate must block absent or unverifiable evidence without broker I/O."""

import importlib
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
evaluate_run = importlib.import_module("quantqmt.acceptance").evaluate_run


LEGACY_RUN = Path("E:/quantcode/_framework/backtests/results/qmt/20261022_102112_776673")


def assert_blocked(result):
    assert result["eligible"] is False
    assert isinstance(result["checks"], dict)
    assert isinstance(result["blockers"], list)
    assert result["blockers"], "A blocked gate must identify the evidence gap"


def copy_legacy_run(tmp_path):
    folder = tmp_path / "legacy_run"
    folder.mkdir()
    for name in ("summary.json", "equity.csv", "fills.csv"):
        shutil.copyfile(LEGACY_RUN / name, folder / name)
    return folder


def test_existing_legacy_run_is_not_prelive_eligible(tmp_path):
    # The historical engineering run lacks a frozen run identity and separate
    # OOS, corporate-action, daily marking, broker-lifecycle and risk approvals.
    folder = copy_legacy_run(tmp_path)

    assert_blocked(evaluate_run(folder))


def test_summary_cannot_self_assert_prelive_approval(tmp_path):
    folder = copy_legacy_run(tmp_path)
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8-sig"))
    summary.update(eligible=True, approved=True)
    (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")

    assert_blocked(evaluate_run(folder))


@pytest.mark.parametrize("kind", ["missing", "empty", "file"])
def test_invalid_run_locations_report_blockers_instead_of_raising(tmp_path, kind):
    path = tmp_path / "run"
    if kind == "empty":
        path.mkdir()
    elif kind == "file":
        path.write_text("not a run directory", encoding="utf-8")

    assert_blocked(evaluate_run(path))


@pytest.mark.parametrize("name", ["summary.json", "manifest.json"])
def test_malformed_json_evidence_reports_blockers_instead_of_raising(tmp_path, name):
    folder = copy_legacy_run(tmp_path)
    (folder / name).write_text("{ definitely not valid json", encoding="utf-8")

    assert_blocked(evaluate_run(folder))
