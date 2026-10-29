"""Back up and link existing workspace entrypoints to the single installed core."""

import argparse
import json
import shutil
import uuid
from pathlib import Path


def link_workspace(workspace, project, apply=False):
    workspace, project = Path(workspace).resolve(), Path(project).resolve()
    if not (workspace / "_framework/strategies/base.py").is_file():
        raise ValueError("The existing research workspace/strategy interface is required")
    if not (project / "quantqmt/engine.py").is_file():
        raise ValueError("Canonical quantqmt implementation missing")
    targets = {}
    for name in ("connection", "market", "engine", "storage", "strategies", "broker_validation"):
        targets[workspace / ("_framework/qmt/" + name + ".py")] = (
            '"""Compatibility import; canonical implementation lives in quantqmt."""\n'
            "import importlib\nimport sys\n\n"
            'sys.modules[__name__] = importlib.import_module("quantqmt.' + name + '")\n'
        )
    targets[workspace / "_framework/qmt/cli.py"] = (
        '"""Compatibility command for the retained daily core."""\n'
        "import importlib\nimport sys\n\n"
        'if __name__ == "__main__":\n    sys.exit(importlib.import_module("quantqmt.cli").main())\n'
        'else:\n    sys.modules[__name__] = importlib.import_module("quantqmt.cli")\n'
    )
    targets[workspace / "_framework/qmt/qmt_bridge.py"] = (
        "# coding: utf-8\n# Canonical full-QMT source; reload the model after installation.\n"
        "_path = " + json.dumps(str(project / "qmt/etf_bridge.py"), ensure_ascii=False) + "\n"
        'with open(_path, encoding="utf-8-sig") as _source:\n'
        '    exec(compile(_source.read(), _path, "exec"), globals())\n'
    )
    targets[workspace / "_scripts/start_qmt_paper.ps1"] = (
        "# Mainline runner now requires -DailyProfile and -ActionsReview.\n& "
        + "'"
        + str(project / "scripts/start_daily_paper.ps1").replace("'", "''")
        + "' @args\nexit $LASTEXITCODE\n"
    )
    backup = workspace / "_framework/logs/qmt" / ("code_backup_" + uuid.uuid4().hex[:12])
    changed = []
    for path, text in targets.items():
        if not path.resolve().is_relative_to(workspace):
            raise ValueError("Compatibility target escapes the selected workspace")
        if path.exists() and path.read_text(encoding="utf-8-sig") == text:
            continue
        changed.append(str(path))
        if apply:
            if path.exists():
                saved = backup / path.relative_to(workspace)
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, saved)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return {
        "applied": apply,
        "changed": changed,
        "backup": str(backup) if apply and changed else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default="E:/quantcode")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            link_workspace(args.workspace, Path(__file__).resolve().parents[1], args.apply),
            ensure_ascii=False,
            indent=2,
        )
    )
