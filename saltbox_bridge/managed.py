"""Managed YAML overrides and operation receipts on the controller."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import salt.utils.yaml  # type: ignore[import-untyped]
from saltbox_bridge_messages import ConfigurationValues

ROOT = Path('/var/lib/saltbox-bridge/configuration')
SALT_FILE = Path('/etc/salt/master.d/zzz-saltbox-managed.conf')
BRIDGE_FILE = Path('/etc/salt/saltbox.d/zzz-saltbox-managed.conf')
BASE_FILE = Path('/etc/salt/saltbox')


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            name.replace(path)
        finally:
            name.unlink(missing_ok=True)


def write(path: Path, data: Any) -> None:
    atomic_write(path, json.dumps(data, allow_nan=False).encode())


def read(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf-8'))


@contextmanager
def locked(root: Path) -> Generator[None, None, None]:
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    with (root / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def overrides(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    values = salt.utils.yaml.safe_load(path.read_text(encoding='utf-8'))
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ValueError
    return values


def bridge_overrides() -> dict[str, Any]:
    return dict(ConfigurationValues.model_validate({'salt': {}, 'bridge': overrides(BRIDGE_FILE)}).bridge)


@contextmanager
def update_files(changes: dict[Path, dict[str, Any]]) -> Generator[None, None, None]:
    """Undo incomplete file writes before reporting save failure. Never undo a restart."""
    previous: dict[Path, bytes | None] = {}
    try:
        for path, values in changes.items():
            target = path.resolve()
            if target != path and target not in {ROOT / 'salt.conf', ROOT / 'bridge.conf'}:
                msg = 'Unexpected configuration link'
                raise ValueError(msg)
            old = target.read_bytes() if target.exists() else None
            atomic_write(target, salt.utils.yaml.safe_dump(values, default_flow_style=False).encode())
            previous[target] = old
        yield
    except Exception:
        for target, old in previous.items():
            if old is None:
                target.unlink(missing_ok=True)
            else:
                atomic_write(target, old)
        raise
