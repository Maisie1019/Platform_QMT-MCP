"""Contain research artifacts within the configured workspace."""

import hashlib
from pathlib import Path

from .config import config


def workspace_path(value, must_exist=False):
    root = Path(config.workspace.root).resolve()
    candidate = Path(value)
    path = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Path must stay within the quant workspace')
    if must_exist and not path.is_file():
        raise FileNotFoundError(str(path))
    return path


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def list_workspace_files(pattern='*.py', limit=100):
    if not 1 <= limit <= 500 or '..' in Path(pattern).parts or Path(pattern).is_absolute():
        raise ValueError('Use a relative glob and limit between 1 and 500')
    root = Path(config.workspace.root).resolve()
    result = []
    for candidate in root.rglob(pattern):
        if any(part.startswith('.') or part == '__pycache__' for part in candidate.relative_to(root).parts):
            continue
        if candidate.is_file() and candidate.resolve().is_relative_to(root):
            result.append(str(candidate.relative_to(root)))
            if len(result) >= limit:
                break
    return {'root': str(root), 'files': result, 'limit': limit}
