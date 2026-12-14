from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from saltbox_bridge_messages import (
    MAX_LOOP_INTERVAL,
    BridgeConfigurationCommandResponse,
    ConfigurationValues,
    ControllerConfiguration,
    CoreConfigurationCommandRequest,
    Result,
    decode_value,
    fingerprint,
    value_kind,
)

from saltbox_bridge import managed
from saltbox_bridge.additional_options import managed_options, option_catalog
from saltbox_bridge.configuration import collect_configuration
from saltbox_bridge.managed import locked, read, write

logger = logging.getLogger(__name__)
BOOT_ID = uuid4().hex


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


def stage(cmd: CoreConfigurationCommandRequest, opts: dict[str, Any]) -> None:
    if 'loop_interval' in cmd.changes.salt:
        interval = cmd.changes.salt['loop_interval']
        if type(interval) is not int or not 1 <= interval <= MAX_LOOP_INTERVAL:
            raise ValueError
    custom = managed_options(managed.SALT_FILE)
    values = ConfigurationValues.model_validate(
        {
            'salt': {k: v for k, v in managed.overrides(managed.SALT_FILE).items() if k not in custom},
            'bridge': managed.bridge_overrides(),
        }
    ).model_dump()
    for section, items in cmd.changes.model_dump(exclude={'custom'}).items():
        values[section].update(items)
    apply_custom(custom, cmd.changes.custom)
    values['salt'].update(custom)
    files = {}
    if cmd.changes.salt or cmd.changes.custom:
        files[managed.SALT_FILE] = values['salt']
    if cmd.changes.bridge:
        files[managed.BRIDGE_FILE] = values['bridge']
    with managed.update_files(files):
        saved = snapshot(cmd.master, opts).saved
        check_deployment(saved, opts)
        if not matches(saved, cmd.changes):
            raise ValueError


def confirm_restart() -> None:
    """Only a newly connected engine may acknowledge a pending restart."""
    root = managed.ROOT
    if not (root / 'restart').exists():
        return
    with locked(root):
        request = read(root / 'restart')
        if request and request['boot'] != BOOT_ID:
            write(root / request['operation'], 'applied')
            (root / 'restart').unlink()


def restart_master(operation: str) -> None:
    root = managed.ROOT
    with locked(root):
        if read(root / 'restart') != {'operation': operation, 'boot': BOOT_ID}:
            return
        try:
            if os.getenv('SALTBOX_CONFIGURATION_CONTAINER'):
                os.kill(1, signal.SIGTERM)
            else:
                subprocess.run(
                    ['/usr/bin/systemctl', '--no-block', 'restart', 'salt-master.service'],
                    check=True,
                    timeout=10,
                )
        except (OSError, subprocess.SubprocessError):
            logger.exception('Could not restart salt-master for %s', operation)
            write(root / operation, 'failed')
            (root / 'restart').unlink(missing_ok=True)


def execute(root: Path, cmd: CoreConfigurationCommandRequest, opts: dict[str, Any]) -> Result:
    operation = 'op' + cmd.operation_id.hex
    receipt = read(root / operation)
    if receipt is not None or cmd.action == 'status':
        return receipt or 'unknown'
    if (root / 'restart').exists():
        return 'blocked'
    current = snapshot(cmd.master, opts)
    if fingerprint(current) != cmd.expected:
        return 'conflict'
    if cmd.action == 'apply':
        check_deployment(current.saved, opts)
    else:
        stage(cmd, opts)
    if cmd.action in {'apply', 'save_apply'}:
        write(root / 'restart', {'operation': operation, 'boot': BOOT_ID})
        return 'restarting'
    return 'saved'


def handle(
    cmd: CoreConfigurationCommandRequest, master: str, opts: dict[str, Any]
) -> BridgeConfigurationCommandResponse | None:
    if cmd.master != master or abs(time.time() - cmd.issued) > 60:
        return None
    receipt = BridgeConfigurationCommandResponse(
        master=master, operation_id=cmd.operation_id, nonce=cmd.nonce, result='failed'
    )
    root = managed.ROOT
    with locked(root):
        try:
            receipt.result = execute(root, cmd, opts)
        except (ValueError, OSError) as exc:
            logger.warning(
                'Configuration write rejected for %s, operation %s (%s)', master, cmd.operation_id, type(exc).__name__
            )
            receipt.result = 'invalid' if isinstance(exc, ValueError) else 'failed'
        else:
            with suppress(ValueError, OSError):
                receipt.snapshot = snapshot(master, opts)
        if cmd.action != 'status':
            write(root / ('op' + cmd.operation_id.hex), receipt.result)
    return receipt
