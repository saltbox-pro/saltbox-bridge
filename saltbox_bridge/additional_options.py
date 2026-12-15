"""Export only the additional values explicitly owned by Salt.Box."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import salt.config  # type: ignore[import-untyped]
import salt.utils.data  # type: ignore[import-untyped]
from saltbox_bridge_messages import OptionHint, SaltOptions, decode_value, encode_value, public_name, value_kind

from saltbox_bridge import managed
from saltbox_bridge.managed import BRIDGE_SECTION, overrides

_TYPES = {
    str: 'string',
    int: 'integer',
    float: 'number',
    bool: 'boolean',
    dict: 'object',
    list: 'array',
    type(None): 'null',
}


@lru_cache(maxsize=1)
def option_catalog() -> dict[str, OptionHint]:
    catalog = {}
    for name, default in salt.config.DEFAULT_MASTER_OPTS.items():
        if name in SaltOptions.__annotations__ or name == BRIDGE_SECTION or not public_name(name):
            continue
        rule = salt.config.VALID_OPTS.get(name)
        allowed = rule if isinstance(rule, tuple) else (rule,)
        kinds = [_TYPES[item] for item in allowed if item in _TYPES]
        if not kinds and value_kind(default):
            kinds = [value_kind(default)]
        if kinds:
            safe = value_kind(default) in {'boolean', 'integer', 'number', 'null'} or (
                bool(value_kind(default)) and default in ('', [], {})
            )
            catalog[name] = OptionHint(kinds=kinds, default_json=encode_value(default) if safe else None)
    return catalog


def custom_options(values: dict) -> dict:
    return {k: v for k, v in values.items() if k != BRIDGE_SECTION and k not in SaltOptions.__annotations__}


@lru_cache(maxsize=1)
def startup_options(path: Path, pidfile: str) -> dict[str, Any]:
    record = managed.read(managed.ROOT / 'current', {})
    if 'active_custom' in record and record['instance'] == managed.instance(pidfile):
        return {key: decode_value(value) for key, value in record['active_custom'].items()}
    return custom_options(overrides(path))


def normalized(name: str, value: Any) -> Any:
    if name == 'nodegroups':
        if value is None:
            return {}
        if salt.utils.data.is_dictlist(value):
            return salt.utils.data.repack_dictlist(value)
    if name == 'discovery' and value is not None and value is not False:
        if value is True:
            value = {}
        if not isinstance(value, dict) or value.keys() - {'port', 'mapping', 'attempts', 'pause', 'match'}:
            raise ValueError
        return {'port': 4520, 'mapping': {}, **value}
    return value


def contains(actual: Any, owned: Any) -> bool:
    if isinstance(owned, dict) and isinstance(actual, dict):
        return all(k in actual and contains(actual[k], v) for k, v in owned.items())
    if isinstance(owned, list) and isinstance(actual, list):
        # Salt combines matching lists from multiple files and suppresses duplicates.
        # Equality in Python conflates True with 1. Compare typed JSON in order.
        items = iter(encode_value(item) for item in actual)
        return all(encode_value(expected) in items for expected in owned)
    return type(actual) is type(owned) and actual == owned


def tracked_values(
    managed: dict[str, Any], effective: dict[str, Any], *, running: bool = False
) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for name, value in managed.items():
        if name not in effective or not contains(normalized(name, effective[name]), normalized(name, value)):
            # Keep ignored legacy overrides visible on disk for removal. Never export another file's value.
            if running and name in {'environment', 'saltenv'} and 'environment' in effective:
                continue
            raise ValueError
        # The effective map may also include private data from another file.
        result[name] = encode_value(value)
    return result
