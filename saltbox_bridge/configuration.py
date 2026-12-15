from __future__ import annotations

import hashlib
import logging
from copy import deepcopy
from glob import glob
from pathlib import Path
from typing import Any

import salt.config  # type: ignore[import-untyped]
import salt.utils.dictupdate  # type: ignore[import-untyped]
import salt.version  # type: ignore[import-untyped]
from pydantic import ValidationError
from saltbox_bridge_messages import (
    BridgeConfigurationResponse,
    BridgeOptions,
    ConfigurationValues,
    ControllerConfiguration,
    SaltOptions,
)

from saltbox_bridge import __version__, config, managed
from saltbox_bridge.additional_options import custom_options, option_catalog, startup_options, tracked_values


def _revision(path: Path) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_ctime_ns, info.st_size


class Sources:
    """A read-only view of the inputs used for both the snapshot and the proposed edit."""

    def __init__(self) -> None:
        self.revisions = {path: _revision(path) for path in (managed.BASE_FILE, managed.SALT_FILE)}
        self.files: dict[Path, dict] = {}
        self.patterns: dict[str, list[str]] = {}

    def unchanged(self) -> bool:
        return all(_revision(path) == rev for path, rev in self.revisions.items()) and all(
            sorted(glob(pattern)) == files  # noqa: PTH207 - absolute globs
            for pattern, files in self.patterns.items()
        )

    def read(self, path: Path) -> dict:
        if path not in self.files:
            self.revisions.setdefault(path, _revision(path))
            self.files[path] = managed.read_yaml(path)
        # Salt merges nested lists and dictionaries in place.
        return deepcopy(self.files[path])

    def matching(self, name: str, candidate: dict | None) -> list[Path]:
        if name not in self.patterns:
            self.patterns[name] = sorted(glob(name))  # noqa: PTH207 - absolute globs
        paths = [Path(p) for p in self.patterns[name]]
        if candidate is not None and managed.SALT_FILE.match(name) and managed.SALT_FILE not in paths:
            paths = sorted([*paths, managed.SALT_FILE])
        return paths

    def includes(self, parent: Path, patterns: Any, stack: set[Path], candidate: dict | None) -> dict:
        if not patterns:
            return {}
        result: dict[str, Any] = {}
        if isinstance(patterns, str):
            patterns = [patterns]
        if not isinstance(patterns, list):
            raise ValueError
        for pattern in patterns:
            name = str(parent / Path(pattern).expanduser())
            for path in self.matching(name, candidate):
                resolved = path.resolve()
                if resolved in stack:
                    raise ValueError
                values = deepcopy(candidate) if path == managed.SALT_FILE and candidate is not None else self.read(path)
                if values.get('schedule') and 'schedule' in result:
                    result['schedule'].update(values['schedule'])
                if values.get('include'):
                    values.update(self.includes(path.parent, values['include'], stack | {resolved}, candidate))
                salt.utils.dictupdate.update(result, values, recursive_update=True, merge_lists=True)
        return result

    def effective(self, path: Path, candidate: dict | None = None) -> dict:
        defaults = salt.config.DEFAULT_MASTER_OPTS
        self.revisions.setdefault(path, _revision(path))
        main = self.read(path) if self.revisions[path] is not None else {}
        stack = {path.resolve()}
        implicit = self.includes(
            path.parent, main.get('default_include', defaults['default_include']), stack, candidate
        )
        if self.revisions[path] is None and not implicit:
            raise FileNotFoundError
        explicit = self.includes(path.parent, main.get('include', []), stack, candidate)
        values = {**defaults, **main, **implicit, **explicit}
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


def saved_values(effective: dict, owned: dict) -> tuple[ConfigurationValues, config.Settings]:
    bridge = managed.bridge_options(effective)
    settings = config.Settings(**bridge)
    custom = tracked_values(custom_options(owned), effective)
    return select_values(effective, settings, bridge.get('log_level'), custom), settings


def snapshot(opts: dict, sources: Sources) -> ControllerConfiguration:
    effective = sources.effective(Path(opts['conf_file']))
    running = select_values(
        opts,
        config.SETTINGS,
        config.SETTINGS.log_level,
        tracked_values(startup_options(managed.SALT_FILE, opts.get('pidfile', '')), opts, running=True),
    )
    saved, _ = saved_values(effective, sources.files.get(managed.SALT_FILE, {}))
    if not sources.unchanged():
        msg = 'Configuration changed during read'
        raise OSError(msg)
    return ControllerConfiguration(
        write_protocol=2,
        source_revision=hashlib.sha256(repr(sources.revisions).encode()).hexdigest(),
        catalog=option_catalog(),
        salt_version=salt.version.__version__,
        bridge_version=__version__,
        running=running,
        saved=saved,
    )


def collect_configuration(master: str, opts: dict[str, Any]) -> BridgeConfigurationResponse:
    try:
        return BridgeConfigurationResponse(master=master, schema_version=1, configuration=snapshot(opts, Sources()))
    except ValidationError:
        return BridgeConfigurationResponse(
            master=master, schema_version=1, configuration=None, error='invalid_configuration'
        )
    except Exception as exc:
        # Parser errors can contain credentials. Never forward their text or traceback.
        logging.getLogger(__name__).warning('Cannot read configuration for %s (%s)', master, type(exc).__name__)
        return BridgeConfigurationResponse(master=master, schema_version=1, configuration=None, error='read_failed')
