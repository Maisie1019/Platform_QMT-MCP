import json
from types import SimpleNamespace

import pytest

from src.tools import daily_tool


def test_account_tool_accepts_workspace_directories_and_blocked_gate_response(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(daily_tool.config.workspace, "root", str(tmp_path))
    directory = tmp_path / "run"
    directory.mkdir()
    seen = []

    def invoke(args, **kwargs):
        seen.extend(args)
        return SimpleNamespace(returncode=3, stdout=json.dumps({"eligible": False}), stderr="")

    monkeypatch.setattr(daily_tool.subprocess, "run", invoke)
    assert daily_tool.daily_command("acceptance", run=str(directory)) == {"eligible": False}
    assert str(directory) in seen


def test_account_tool_still_rejects_paths_outside_workspace(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setattr(daily_tool.config.workspace, "root", str(root))
    with pytest.raises(ValueError, match="workspace"):
        daily_tool.daily_command("acceptance", run=str(tmp_path))
