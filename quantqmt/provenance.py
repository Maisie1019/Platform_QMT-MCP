"""Small, deterministic identities shared by snapshots, accounts and acceptance."""

import hashlib
import importlib.metadata
import inspect
import json
import platform
from pathlib import Path


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(value):
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run_identity(config, strategy, data_manifest):
    module = inspect.getmodule(type(strategy))
    files = {str(p.resolve()): file_hash(p) for p in Path(__file__).parent.glob("*.py")}
    if module and getattr(module, "__file__", None):
        source = Path(module.__file__).resolve()
        files[str(source)] = file_hash(source)
    # Accounts and terminal locations are private, and are not part of research identity.
    public = {k: v for k, v in config.items()
              if k not in {"simulation_account", "qmt_install", "workspace"}}
    strategy_config = vars(strategy.config) if hasattr(strategy, "config") else {}
    result = {"config": public, "strategy_config": strategy_config,
              "data": data_manifest, "code_sha256": files,
              "environment": {"python": platform.python_version(),
                              **{n: importlib.metadata.version(n) for n in ("pandas", "numpy")}}}
    return {**result, "identity": fingerprint(result)}
