"""Discover option types locally. Export values only for Salt.Box-owned overrides."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any

import salt.config  # type: ignore[import-untyped]
from saltbox_bridge_messages.additional_options import encode_value, public_name, value_kind
from saltbox_bridge_messages.configuration import OptionHint, SaltOptions

from saltbox_bridge.managed import read

_TYPES = {
    str: 'string',
    int: 'integer',
    float: 'number',
    bool: 'boolean',
    dict: 'object',
    list: 'array',
    type(None): 'null',
}


def option_catalog() -> dict[str, OptionHint]:
    catalog = {}
    for name, default in salt.config.DEFAULT_MASTER_OPTS.items():
        if name in SaltOptions.__annotations__ or not public_name(name):
            continue
        rule = salt.config.VALID_OPTS.get(name)
        allowed = rule if isinstance(rule, tuple) else (rule,)
        kinds = [_TYPES[item] for item in allowed if item in _TYPES]
        if not kinds and value_kind(default):
            kinds = [value_kind(default)]
        if kinds:
            # Never include paths, file contents or credentials from the host.
            safe = value_kind(default) in {'boolean', 'integer', 'number', 'null'} or (
                bool(value_kind(default)) and default in ('', [], {})
            )
            catalog[name] = OptionHint(kinds=kinds, default_json=encode_value(default) if safe else None)
    return catalog


def managed_options(root: Path) -> dict[str, Any]:
    values = read(root / 'current' / 'salt.conf', {})
    return {name: v for name, v in values.items() if name not in SaltOptions.__annotations__}


@lru_cache(maxsize=1)
def startup_options(root: Path) -> dict[str, Any]:
    # The first snapshot precedes any writes by this Bridge process.
    return managed_options(root)


def tracked_values(managed: dict[str, Any], effective: dict[str, Any]) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for name, value in managed.items():
        encoded = encode_value(value)
        if name not in effective or encoded != encode_value(deepcopy(effective[name])):
            # A higher-priority include may contain a private value. Never forward it.
            raise ValueError
        result[name] = encoded
    return result
