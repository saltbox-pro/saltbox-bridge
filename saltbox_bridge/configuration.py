from __future__ import annotations

from glob import glob
from pathlib import Path
from typing import Any

import salt.config  # type: ignore[import-untyped]
import salt.utils.yaml  # type: ignore[import-untyped]
import salt.version  # type: ignore[import-untyped]
from pydantic import ValidationError
from saltbox_bridge_messages.configuration import (
    BridgeConfigurationResponse,
    BridgeOptions,
    ConfigurationValues,
    ControllerConfiguration,
    SaltOptions,
)

from saltbox_bridge import __version__
from saltbox_bridge.managed import bridge_overrides


def _read_yaml(path: Path) -> dict[str, Any]:
    # Salt's normal loader can rename broken schedules and log raw YAML.
    with path.open(encoding='utf-8') as stream:
        values = salt.utils.yaml.safe_load(stream)
    if values is None:
        return {}
    if not isinstance(values, dict):
        msg = 'Expected a settings mapping'
        raise ValueError(msg)
    return values


def _includes(parent: Path, patterns: Any, stack: set[Path], *, optional: bool = False) -> dict[str, Any]:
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
            values = _read_yaml(path)
            result.update(values)
            if values.get('include'):
                result.update(_includes(path.parent, values['include'], stack | {resolved}))
    return result


def read_saved_salt(path: Path) -> dict[str, Any]:
    # Only scalar settings are collected. Explicit includes win over master.d.
    defaults = salt.config.DEFAULT_MASTER_OPTS
    has_main = path.is_file()
    main = _read_yaml(path) if has_main else {}
    stack = {path.resolve()}
    implicit = _includes(path.parent, main.get('default_include', defaults['default_include']), stack, optional=True)
    if not has_main and not implicit:
        raise FileNotFoundError
    explicit = _includes(path.parent, main.get('include', []), stack)
    values = {**defaults, **main, **implicit, **explicit}
    # Match the scalar normalization in Salt 3008.5 apply_master_config.
    for key in ('auto_accept', 'open_mode'):
        values[key] = values[key] is True
    if values.get('peer') and values['worker_threads'] < 3:
        values['worker_threads'] = 3
    return values


def select_values(opts: dict[str, Any], settings: object, log_level: str | None = None) -> ConfigurationValues:
    salt_values = {key: opts[key] for key in SaltOptions.__annotations__ if key in opts}
    bridge_values = {
        key: getattr(settings, key)
        for key in BridgeOptions.__annotations__
        if key != 'log_level' and hasattr(settings, key)
    }
    if log_level is not None:
        bridge_values['log_level'] = log_level
    return ConfigurationValues.model_validate({'salt': salt_values, 'bridge': bridge_values})


def collect_configuration(master: str, opts: dict[str, Any]) -> BridgeConfigurationResponse:
    from saltbox_bridge.config import BRIDGE_LOG_LEVEL, SETTINGS, load_settings

    try:
        running = select_values(opts, SETTINGS, BRIDGE_LOG_LEVEL)
        saved = select_values(
            read_saved_salt(Path(opts['conf_file'])), load_settings(), bridge_overrides().get('log_level')
        )
        configuration = ControllerConfiguration(
            salt_version=salt.version.__version__, bridge_version=__version__, running=running, saved=saved
        )
        return BridgeConfigurationResponse(master=master, schema_version=1, configuration=configuration)
    except ValidationError:
        return BridgeConfigurationResponse(
            master=master, schema_version=1, configuration=None, error='invalid_configuration'
        )
    except Exception:
        # Parser errors can contain credentials. Never forward their text or traceback.
        return BridgeConfigurationResponse(master=master, schema_version=1, configuration=None, error='read_failed')
