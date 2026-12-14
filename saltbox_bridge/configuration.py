from __future__ import annotations

import hashlib
import logging
from glob import glob
from pathlib import Path
from typing import Any

import salt.config  # type: ignore[import-untyped]
import salt.utils.yaml  # type: ignore[import-untyped]
import salt.version  # type: ignore[import-untyped]
from pydantic import ValidationError
from saltbox_bridge_messages import (
    BridgeConfigurationResponse,
    BridgeOptions,
    ConfigurationValues,
    ControllerConfiguration,
    SaltOptions,
)

from saltbox_bridge import __version__, managed
from saltbox_bridge.additional_options import managed_options, option_catalog, startup_options, tracked_values
from saltbox_bridge.managed import bridge_overrides


def track_file(path: Path, source: list[tuple[str, int, int, int]]) -> None:
    # Detect external edits without sending hashes of files containing secrets.
    info = path.stat()
    source.append((str(path), info.st_ino, info.st_ctime_ns, info.st_size))


def _read_yaml(path: Path, source: list[tuple[str, int, int, int]] | None) -> dict[str, Any]:
    # Salt's normal loader can rename broken schedules and log raw YAML.
    if source is not None:
        track_file(path, source)
    content = path.read_bytes()
    values = salt.utils.yaml.safe_load(content.decode('utf-8'))
    if values is None:
        return {}
    if not isinstance(values, dict):
        msg = 'Expected a settings mapping'
        raise ValueError(msg)
    return values


def _includes(
    parent: Path,
    patterns: Any,
    stack: set[Path],
    source: list[tuple[str, int, int, int]] | None,
    *,
    optional: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if isinstance(patterns, str):
        patterns = [patterns]
    if not isinstance(patterns, list):
        msg = 'Invalid include list'
        raise ValueError(msg)
    for pattern in patterns:
        paths = sorted(glob(str(parent / Path(pattern).expanduser())))  # noqa: PTH207 - absolute globs
        if not paths and not optional:
            raise FileNotFoundError
        for name in paths:
            path = Path(name)
            resolved = path.resolve()
            if resolved in stack:
                msg = 'Recursive include'
                raise ValueError(msg)
            values = _read_yaml(path, source)
            result.update(values)
            if values.get('include'):
                result.update(_includes(path.parent, values['include'], stack | {resolved}, source))
    return result


def read_saved_salt(path: Path, source: list[tuple[str, int, int, int]] | None = None) -> dict[str, Any]:
    # Explicit includes win over master.d.
    defaults = salt.config.DEFAULT_MASTER_OPTS
    has_main = path.is_file()
    main = _read_yaml(path, source) if has_main else {}
    stack = {path.resolve()}
    implicit = _includes(
        path.parent, main.get('default_include', defaults['default_include']), stack, source, optional=True
    )
    if not has_main and not implicit:
        raise FileNotFoundError
    explicit = _includes(path.parent, main.get('include', []), stack, source)
    values = {**defaults, **main, **implicit, **explicit}
    # Match the scalar normalization in Salt 3008.5 apply_master_config.
    for key in ('auto_accept', 'open_mode'):
        values[key] = values[key] is True
    if values.get('peer') and values['worker_threads'] < 3:
        values['worker_threads'] = 3
    return values


def select_values(
    opts: dict[str, Any], settings: object, log_level: str | None = None, custom: dict[str, str | None] | None = None
) -> ConfigurationValues:
    salt_values = {key: opts[key] for key in SaltOptions.__annotations__ if key in opts}
    bridge_values = {
        key: getattr(settings, key)
        for key in BridgeOptions.__annotations__
        if key != 'log_level' and hasattr(settings, key)
    }
    if log_level is not None:
        bridge_values['log_level'] = log_level
    return ConfigurationValues.model_validate({'salt': salt_values, 'bridge': bridge_values, 'custom': custom or {}})


def collect_configuration(master: str, opts: dict[str, Any]) -> BridgeConfigurationResponse:
    from saltbox_bridge.config import BRIDGE_LOG_LEVEL, SETTINGS, load_settings

    try:
        source: list[tuple[str, int, int, int]] = []
        for path in (managed.BASE_FILE, managed.BRIDGE_FILE):
            if path.exists():
                track_file(path, source)
        effective = read_saved_salt(Path(opts['conf_file']), source)
        running = select_values(
            opts, SETTINGS, BRIDGE_LOG_LEVEL, tracked_values(startup_options(managed.SALT_FILE), opts)
        )
        saved = select_values(
            effective,
            load_settings(),
            bridge_overrides().get('log_level'),
            tracked_values(managed_options(managed.SALT_FILE), effective),
        )
        configuration = ControllerConfiguration(
            write_protocol=2,
            source_revision=hashlib.sha256(repr(source).encode()).hexdigest(),
            catalog=option_catalog(),
            salt_version=salt.version.__version__,
            bridge_version=__version__,
            running=running,
            saved=saved,
        )
        return BridgeConfigurationResponse(master=master, schema_version=1, configuration=configuration)
    except ValidationError:
        return BridgeConfigurationResponse(
            master=master, schema_version=1, configuration=None, error='invalid_configuration'
        )
    except Exception as exc:
        logging.getLogger(__name__).warning('Cannot read configuration for %s (%s)', master, type(exc).__name__)
        # Parser errors can contain credentials. Never forward their text or traceback.
        return BridgeConfigurationResponse(master=master, schema_version=1, configuration=None, error='read_failed')
