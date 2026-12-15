"""Managed YAML overrides and operation receipts on the controller."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import salt.loader  # type: ignore[import-untyped]
import salt.utils.process  # type: ignore[import-untyped]
import salt.utils.yaml  # type: ignore[import-untyped]
from saltbox_bridge_messages import ConfigurationValues

ROOT = Path('/var/lib/saltbox-bridge/configuration')
SALT_FILE = Path('/etc/salt/master.d/zzz-saltbox-managed.conf')
BRIDGE_SECTION = 'saltbox_bridge'
BASE_FILE = Path('/etc/salt/saltbox')


def write(path: Path, value: Any) -> None:
    """Persist an operation receipt under the lock, independently of YAML writes."""
    data = json.dumps(value, allow_nan=False).encode()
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


def instance(pidfile: str) -> list[int | float]:
    pid = 1 if os.getenv('SALTBOX_CONFIGURATION_CONTAINER') else salt.utils.process.get_pidfile(pidfile)
    info = salt.utils.process.get_process_info(pid) if pid > 0 else None
    if not info:
        msg = 'Cannot identify the master process'
        raise OSError(msg)
    return [pid, info['start_time']]


def regular_target() -> bool:
    try:
        info = SALT_FILE.lstat()
    except FileNotFoundError:
        return True
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def read_yaml(path: Path) -> dict[str, Any]:
    if path == SALT_FILE and not regular_target():
        msg = 'Unsafe managed configuration file'
        raise ValueError(msg)
    # The daemon loader can rename broken schedules and log their contents.
    values = salt.utils.yaml.safe_load(path.read_text(encoding='utf-8'))
    if values is None:
        return {}
    if not isinstance(values, dict):
        msg = 'Expected a settings mapping'
        raise ValueError(msg)
    return values


def overrides(path: Path) -> dict[str, Any]:
    return read_yaml(path) if path.exists() else {}


def bridge_options(opts: dict) -> dict[str, Any]:
    values = opts.get(BRIDGE_SECTION, {})
    if not isinstance(values, dict):
        raise ValueError
    return dict(ConfigurationValues.model_validate({'salt': {}, 'bridge': values}).bridge)


def save(opts: dict, values: dict, unchanged: Callable[[], bool]) -> bool:
    # Use the same default include as the master, never an arbitrary path from the request.
    directory = Path(opts['conf_file']).parent
    include = opts['default_include']
    if not isinstance(include, str) or directory / Path(include).parent != SALT_FILE.parent:
        raise ValueError
    wheels = salt.loader.wheels({**opts, 'config_dir': str(directory)}, whitelist=['config'])
    try:
        update = wheels['config.update_config']
        exists = SALT_FILE.exists()
        if not regular_target() or not unchanged():
            return False
        # Salt opens new files with the process umask. Reserve a private regular file first.
        if not exists:
            try:
                SALT_FILE.touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                return False
        if update(SALT_FILE.stem, values) != f'Wrote {SALT_FILE.name}':
            # Wheel returns error text that can contain sensitive data.
            msg = 'Salt could not write the managed configuration'
            raise OSError(msg)
        return True
    finally:
        wheels.destroy()
