"""Run the shared account engine in its pinned research Python environment."""

import json
import logging
import os
import subprocess
from pathlib import Path

from ..config import PROJECT_ROOT, config
from ..workspace import workspace_path


def daily_command(command, *, data=None, run=None, evidence=None, profile=None):
    workspace = Path(config.workspace.root).resolve()
    python = workspace / ".venv-qmt/Scripts/python.exe"
    args = [str(python), "-m", "quantqmt.cli", command]
    for flag, value in (("--data", data), ("--run", run), ("--evidence", evidence)):
        if value:
            path = workspace_path(value)
            if not (path.is_file() if flag == "--evidence" else path.is_dir()):
                raise FileNotFoundError(str(path))
            args.extend([flag, str(path)])
    if profile:
        path = Path(profile).resolve()
        allowed = path.is_relative_to(workspace) or path.is_relative_to(PROJECT_ROOT / "configs")
        if not allowed or path.suffix != ".json" or not path.is_file():
            raise ValueError(
                "Profile must be a JSON file inside the research workspace or project configs"
            )
        args.extend(["--profile", str(path)])
    logging.getLogger(__name__).info("Daily workflow started: %s", command)
    result = subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    )
    logging.getLogger(__name__).info("Daily workflow returned: %s (%s)", command, result.returncode)
    allowed_codes = (0, 2, 3) if command == "connectivity" else (0, 3)
    if result.returncode not in allowed_codes:
        raise RuntimeError(
            result.stderr.strip() or result.stdout.strip() or "Daily workflow failed"
        )
    return json.loads(result.stdout)
