from __future__ import annotations

import os
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from saltbox_bridge_messages.additional_options import decode_value, value_kind
from saltbox_bridge_messages.configuration import MAX_LOOP_INTERVAL, ConfigurationValues, ControllerConfiguration
from saltbox_bridge_messages.configuration_command import (
    ConfigurationCommand,
    ConfigurationReceipt,
    Result,
    fingerprint,
)

from saltbox_bridge.additional_options import managed_options, option_catalog
from saltbox_bridge.configuration import collect_configuration
from saltbox_bridge.managed import KEY, ROOT, activate, create_generation, locked, read, write


def snapshot(master: str, opts: dict) -> ControllerConfiguration:
    data = collect_configuration(master, opts).configuration
    if data is None:
        raise ValueError
    return data


def matches(values: ConfigurationValues, changes: ConfigurationValues) -> bool:
    if any(values.custom.get(key) != value for key, value in changes.custom.items()):
        return False
    data = values.model_dump()
    return all(
        key in data[group] and data[group][key] == value
        for group, items in changes.model_dump(exclude={'custom'}).items()
        for key, value in items.items()
    )


def check_deployment(values: ConfigurationValues, opts: dict) -> None:
    if os.getenv('SALTBOX_CONFIGURATION_CONTAINER') and any(
        name in values.salt and values.salt[name] != opts.get(name) for name in ('publish_port', 'ret_port')
    ):
        raise ValueError
    if not {'redis_ssl_use', 'redis_ssl_cert_reqs'}.intersection(values.bridge):
        return
    from redis import Redis
    from redis.exceptions import AuthenticationError, NoPermissionError, RedisError

    from saltbox_bridge.config import SETTINGS

    tls = values.bridge.get('redis_ssl_use', SETTINGS.redis_ssl_use)
    # Never transmit credentials to test a transport change. A TLS downgrade
    # requires the administrator to reconfigure the connection locally first.
    if not tls:
        if SETTINGS.redis_ssl_use:
            raise ValueError
        return
    try:
        with Redis(
            host=SETTINGS.redis_host,
            port=SETTINGS.redis_port,
            ssl=True,
            ssl_cert_reqs=values.bridge.get('redis_ssl_cert_reqs', SETTINGS.redis_ssl_cert_reqs),
            ssl_ca_certs=SETTINGS.redis_ssl_ca_certs,
            socket_connect_timeout=1,
            socket_timeout=1,
        ) as probe:
            probe.ping()
    except (AuthenticationError, NoPermissionError):
        # A Redis ACL response to anonymous PING confirms the TLS connection.
        return
    except (OSError, RedisError) as exc:
        raise ValueError from exc


def apply_custom(current: dict[str, Any], changes: dict[str, str | None]) -> None:
    catalog = option_catalog()
    for name, encoded in changes.items():
        if encoded is None:
            if name not in current:
                raise ValueError
            del current[name]
            continue
        item = decode_value(encoded)
        if name in catalog and value_kind(item) not in catalog[name].kinds:
            raise ValueError
        if name == 'worker_pools':
            # Empty pools are silently replaced by Salt on startup.
            from salt.config.worker_pools import validate_worker_pools_config  # type: ignore[import-untyped]

            if not item:
                raise ValueError
            validate_worker_pools_config({'worker_pools': item})
        current[name] = item


def stage(root: Path, cmd: ConfigurationCommand, opts: dict) -> str:
    # Keep old fractional values readable, but never write a new fractional interval.
    if 'loop_interval' in cmd.changes.salt:
        interval = cmd.changes.salt['loop_interval']
        if type(interval) is not int or not 1 <= interval <= MAX_LOOP_INTERVAL:
            raise ValueError
    current = (root / 'current').readlink().name
    custom = managed_options(root)
    values = ConfigurationValues.model_validate(
        {
            'salt': {k: v for k, v in read(root / current / 'salt.conf').items() if k not in custom},
            'bridge': read(root / current / 'bridge.json'),
        }
    ).model_dump()
    for section, items in cmd.changes.model_dump(exclude={'custom'}).items():
        values[section].update(items)
    check_deployment(ConfigurationValues.model_validate(values), opts)
    if cmd.changes.custom:
        apply_custom(custom, cmd.changes.custom)
    values['salt'].update(custom)
    generation = cmd.operation_id.hex
    create_generation(root, generation, values)
    activate(root, generation)
    try:
        candidate = snapshot(cmd.master, opts)
        if not matches(candidate.saved, cmd.changes):
            raise ValueError
    except Exception:
        activate(root, current)
        raise
    return generation


def validate_startup(master: str, opts: dict) -> bool:
    boot = os.getenv('SALTBOX_CONFIGURATION_BOOT')
    if not boot or (ROOT / 'current').readlink().name == read(ROOT / 'good', 'initial'):
        return True
    try:
        candidate = snapshot(master, opts)
        custom = managed_options(ROOT)
        overrides = ConfigurationValues.model_validate(
            {
                'salt': {k: v for k, v in read(ROOT / 'current' / 'salt.conf').items() if k not in custom},
                'bridge': read(ROOT / 'current' / 'bridge.json'),
                'custom': candidate.saved.custom,
            }
        )
        if not matches(candidate.saved, overrides):
            raise ValueError
        # Salt inherits a null file log level from the console log level.
        if (
            'log_level_logfile' in overrides.salt
            and overrides.salt['log_level_logfile'] is None
            and candidate.running.salt.get('log_level_logfile') == candidate.saved.salt.get('log_level')
        ):
            del overrides.salt['log_level_logfile']
        if matches(candidate.running, overrides):
            return True
    except (ValueError, OSError):
        pass
    write(ROOT / 'invalid', boot)
    return False


def check_revision(cmd: ConfigurationCommand, opts: dict) -> bool:
    try:
        current = snapshot(cmd.master, opts)
    except ValueError:
        # A separate signed recovery request is only valid while the snapshot is unreadable.
        if cmd.action != 'rollback' or cmd.expected != 'recover-unreadable':
            raise
    else:
        if fingerprint(current) != cmd.expected:
            return False
        if cmd.action == 'apply':
            check_deployment(current.saved, opts)
    return True


def execute(root: Path, cmd: ConfigurationCommand, opts: dict) -> Result:
    operation = 'op' + cmd.operation_id.hex
    receipt = root / operation
    existing = read(receipt)
    if existing == 'unknown' and read(root / 'awaiting_ready') == {
        'boot': os.getenv('SALTBOX_CONFIGURATION_BOOT'),
        'operation': operation,
    }:
        # Redis can deliver a status poll before the supervisor observes full readiness.
        return 'restarting'
    if existing is not None or cmd.action == 'status':
        return existing or 'unknown'
    if (root / 'restart').exists():
        return 'blocked'
    if not check_revision(cmd, opts):
        return 'conflict'
    generation = (root / 'current').readlink().name
    if cmd.action == 'rollback':
        good = read(root / 'good', 'initial')
        generation = good if generation != good else read(root / 'previous')
        if not generation:
            return 'blocked'
        activate(root, generation)
    elif cmd.action != 'apply':
        generation = stage(root, cmd, opts)
    if cmd.action in {'apply', 'save_apply', 'rollback'}:
        write(root / 'restart', {'operation': operation, 'generation': generation})
        return 'restarting'
    return 'saved'


def handle(cmd: ConfigurationCommand, master: str, opts: dict[str, Any]) -> ConfigurationReceipt | None:
    if cmd.master != master or abs(time.time() - cmd.issued) > 60 or not KEY.is_file():
        return None
    key = KEY.read_bytes()
    if not cmd.verified(key) or not os.getenv('SALTBOX_CONFIGURATION_BOOT'):
        return None
    receipt = ConfigurationReceipt(master=master, operation_id=cmd.operation_id, nonce=cmd.nonce, result='failed')
    with locked(ROOT):
        try:
            receipt.result = execute(ROOT, cmd, opts)
        except (ValueError, OSError):
            receipt.result = 'invalid'
        else:
            # A failed read during recovery must not overwrite the restart receipt.
            with suppress(ValueError, OSError):
                receipt.snapshot = snapshot(master, opts)
        if cmd.action != 'status':
            write(ROOT / ('op' + cmd.operation_id.hex), receipt.result)
    receipt.sign(key)
    return receipt
