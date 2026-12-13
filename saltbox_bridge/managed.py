"""On-disk generations shared by the Bridge and the independent master supervisor."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path('/var/lib/saltbox-bridge/configuration')
KEY = Path('/etc/salt/saltbox-configuration.key')
LINK = Path('/etc/salt/master.d/zzz-saltbox-managed.conf')


def write(path: Path, data: Any) -> None:
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, allow_nan=False)
        tmp.flush()
        os.fsync(tmp.fileno())
    Path(tmp.name).replace(path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf-8'))


@contextmanager
def locked(root: Path) -> Generator[None, None, None]:
    with (root / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def activate(root: Path, generation: str) -> None:
    if not generation.isalnum() or not (root / generation / 'salt.conf').is_file():
        raise ValueError
    tmp = root / 'next'
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(generation)
    tmp.replace(root / 'current')


def create_generation(root: Path, generation: str, values: dict[str, Any]) -> None:
    directory = root / generation
    directory.mkdir(mode=0o700)
    write(directory / 'salt.conf', values['salt'])
    write(directory / 'bridge.json', values['bridge'])


def provision(root: Path, link: Path) -> None:
    root.mkdir(exist_ok=True, mode=0o700, parents=True)
    with locked(root):
        if not (root / 'current').is_symlink():
            create_generation(root, 'initial', {'salt': {}, 'bridge': {}})
            activate(root, 'initial')
        target = root / 'current' / 'salt.conf'
        if not link.is_symlink():
            link.symlink_to(target)
        if link.readlink() != target:
            raise ValueError


def bridge_overrides() -> dict[str, Any]:
    from saltbox_bridge_messages.configuration import ConfigurationValues

    values = read(ROOT / 'current' / 'bridge.json', {})
    return dict(ConfigurationValues(salt={}, bridge=values).bridge)


def report_engine_started() -> None:
    boot = os.getenv('SALTBOX_CONFIGURATION_BOOT')
    if boot:
        write(ROOT / 'engine', boot)


def report_started() -> None:
    boot = os.getenv('SALTBOX_CONFIGURATION_BOOT')
    if boot:
        write(ROOT / 'ready', boot)
