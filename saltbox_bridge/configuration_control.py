from __future__ import annotations

import logging
import os
import shlex
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, cast

import redis
from salt.config.worker_pools import get_worker_pools_config, validate_worker_pools_config  # type: ignore[import-untyped]
from saltbox_bridge_messages import (
    MAX_LOOP_INTERVAL,
    READ_ONLY_SALT,
    BridgeConfigurationCommandResponse,
    ConfigurationValues,
    ControllerConfiguration,
    CoreConfigurationCommandRequest,
    Result,
    decode_value,
    get_pending_parameters,
    public_name,
    value_kind,
)

from saltbox_bridge import config, managed
from saltbox_bridge.additional_options import option_catalog
from saltbox_bridge.configuration import Sources, saved_values, snapshot
from saltbox_bridge.managed import locked, read, write

logger = logging.getLogger(__name__)
RESTART_TIMEOUT = 180
COMMAND_WINDOW = 60


class RestartReceipt(BridgeConfigurationCommandResponse):
    """Only the handler that reserved the restart returns this local marker."""


def check_redis(settings: config.Settings) -> None:
    if not settings.redis_ssl_use:
        if config.SETTINGS.redis_ssl_use:
            raise ValueError
        return
    try:
        # Never transmit credentials to test a transport change.
        with redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            ssl=True,
            ssl_cert_reqs=settings.redis_ssl_cert_reqs,
            ssl_ca_certs=settings.redis_ssl_ca_certs,
            socket_connect_timeout=1,
            socket_timeout=1,
        ) as probe:
            probe.ping()
    except (redis.AuthenticationError, redis.exceptions.NoPermissionError):
        return
    except (OSError, redis.RedisError) as exc:
        raise ValueError from exc


def check_sync(pillar: dict[str, Any], name: str, source: str) -> None:
    host = pillar[f'{name}_server']
    if not host:
        raise ValueError
    # OpenSSH consults both files, but adds new host keys only to the first one.
    ssh = shlex.join(
        [
            'ssh',
            '-F',
            '/dev/null',
            '-oBatchMode=yes',
            '-oStrictHostKeyChecking=accept-new',
            f'-oUserKnownHostsFile=/dev/null "{pillar["ssh_dir"]}/known_hosts"',
            '-oIdentitiesOnly=yes',
            f'-oIdentityFile="{pillar[name + "_privkey"]}"',
            '-p',
            str(pillar[f'{name}_port']),
        ]
    )
    remote = f'{pillar[name + "_user"]}@{host}:{pillar[source + "_source"]}'
    try:
        subprocess.run(  # noqa: S603 - fixed executable, endpoints from the installation
            ['/usr/bin/rsync', '--list-only', '-e', ssh, '--', remote],
            check=True,
            timeout=1.5,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError from exc


def check_deployment(
    values: ConfigurationValues, current: ControllerConfiguration, action: str, settings: config.Settings
) -> None:
    if os.getenv('SALTBOX_CONFIGURATION_CONTAINER') and any(
        name in values.salt and values.salt[name] != current.running.salt.get(name)
        for name in ('publish_port', 'ret_port')
    ):
        raise ValueError
    before = current.saved.bridge if action == 'save' else current.running.bridge
    after = values.bridge
    if any(after.get(key) != before.get(key) for key in ('redis_ssl_use', 'redis_ssl_cert_reqs')):
        check_redis(settings)
    for name, source in (('sshfs', 'sshfs'), ('salt_conf', 'salt_conf_custom')):
        option = f'{source}_sync_on'
        if after.get(option) and not before.get(option):
            if os.getenv('SALTBOX_SHARED_STORAGE') == '1':
                raise ValueError
            check_sync(settings.sync_pillar(), name, source)


def proposed(changes: ConfigurationValues) -> dict:
    if changes.salt.keys() & READ_ONLY_SALT:
        raise ValueError
    interval = changes.salt.get('loop_interval', 1)
    if (
        type(interval) is not int
        or not 1 <= interval <= MAX_LOOP_INTERVAL
        or changes.salt.get('maintenance_interval', 1) < 1
        or changes.bridge.get('delator_wait_time', 1) < 1
    ):
        raise ValueError
    values: dict[str, Any] = dict(changes.salt)
    if changes.bridge:
        values[managed.BRIDGE_SECTION] = dict(changes.bridge)
    for name, encoded in changes.custom.items():
        if name == managed.BRIDGE_SECTION:
            raise ValueError
        if encoded is None:
            raise ValueError
        if not public_name(name):
            raise ValueError
        item = decode_value(encoded)
        hint = option_catalog().get(name)
        if (hint and value_kind(item) not in hint.kinds) or (name == 'worker_pools' and not item):
            raise ValueError
        values[name] = item
    return values


def prepare(
    cmd: CoreConfigurationCommandRequest, opts: dict, current: ControllerConfiguration, sources: Sources
) -> tuple[dict, ConfigurationValues]:
    if current.managed.salt.keys() & READ_ONLY_SALT:
        raise ValueError
    candidate = proposed(cmd.managed)
    effective = sources.get_effective_config(Path(opts['conf_file']), candidate)
    if 'environment' in effective and (cmd.action != 'save' or cmd.managed.custom.keys() & {'environment', 'saltenv'}):
        # Salt 3008 derives the legacy alias from saltenv, or saltenv from the alias.
        active = effective['saltenv'] if effective['saltenv'] is not None else effective['environment']
        if any(candidate[key] != active for key in ('environment', 'saltenv') if key in candidate):
            raise ValueError
    pools = get_worker_pools_config(effective)
    if pools is not None:
        validate_worker_pools_config({**effective, 'worker_pools': pools})
    saved, settings = saved_values(effective, candidate)
    for section in ('salt', 'bridge', 'custom'):
        actual = getattr(saved, section)
        if any(key not in actual or actual[key] != value for key, value in getattr(cmd.managed, section).items()):
            raise ValueError
    # A nested section in master.d must not mask unrelated inherited Bridge settings.
    for key, value in current.saved.bridge.items():
        if key not in cmd.managed.bridge and key not in current.managed.bridge and saved.bridge.get(key) != value:
            raise ValueError
    if saved.salt.get('publish_port') is not None and saved.salt['publish_port'] == saved.salt.get('ret_port'):
        raise ValueError
    check_deployment(saved, current, cmd.action, settings)
    return candidate, saved


def write_receipt(record: dict[str, Any]) -> None:
    try:
        write(managed.ROOT / 'current', record)
    except (OSError, ValueError, TypeError) as exc:
        logger.error('Could not write receipt for %s (%s)', record['operation'], type(exc).__name__)
        raise


def restart_master(operation: str, *, published: bool) -> None:
    root = managed.ROOT
    with locked(root):
        path = root / 'current'
        record = read(path)
        if not record or record['operation'] != operation or record['result'] != 'restarting' or record.get('sent'):
            return
        if time.time() >= record['deadline']:
            write_receipt({**record, 'result': 'unknown'})
            return
        if not published:
            write_receipt({**record, 'result': 'failed'})
            return
        try:
            write_receipt({**record, 'sent': True})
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
            write_receipt({**record, 'result': 'failed'})


def prior_result(record: dict, cmd: CoreConfigurationCommandRequest, opts: dict) -> Result | None:
    operation = cmd.operation_id.hex
    if operation in record.get('recent', {}):
        return cast(Result, record['recent'][operation][1])
    if record.get('result') == 'restarting':
        if time.time() >= record['deadline']:
            record['result'] = 'unknown'
        elif record.get('sent') and managed.instance(opts['pidfile']) != record['instance']:
            record['result'] = 'applied'
        else:
            return 'restarting' if record['operation'] == operation else 'blocked'
        write_receipt(record)
    if record.get('operation') == operation:
        return cast(Result, record['result'])
    return None


def execute(
    cmd: CoreConfigurationCommandRequest, opts: dict, reply: BridgeConfigurationCommandResponse, record: dict
) -> Result:
    sources = Sources()
    current = reply.snapshot = snapshot(opts, sources)
    # Persist only authorized overrides for this master instance. A new Agent may
    # otherwise mistake a pending deletion on disk for an applied change.
    record['instance'] = managed.instance(opts['pidfile'])
    record['active_custom'] = current.running.custom
    if cmd.action == 'apply' and current.managed != cmd.managed:
        return 'conflict'
    # Reserve the UUID under the lock before any side effects. An interrupted write
    # must leave a terminal receipt, never permission to repeat or restart.
    write_receipt({**record, 'result': 'failed'})
    candidate, expected = prepare(cmd, opts, current, sources)
    reply.snapshot = None
    if cmd.action == 'apply':
        if not sources.is_unchanged():
            return 'conflict'
        reply.snapshot = current
    else:
        try:
            saved = managed.save(opts, candidate, sources.is_unchanged)
        except OSError as exc:
            logger.error('Could not write configuration for %s (%s)', cmd.operation_id, type(exc).__name__)
            return 'failed'
        if not saved:
            return 'conflict'
        updated = reply.snapshot = snapshot(opts, Sources())
        if updated.saved != expected or updated.managed != cmd.managed:
            return 'conflict'
    if cmd.action == 'save' or (reply.snapshot and not get_pending_parameters(reply.snapshot)):
        return 'saved'
    return 'restarting'


def new_receipt(cmd: CoreConfigurationCommandRequest, current: dict, now: float) -> dict[str, Any]:
    # Keep only results of commands still eligible for redelivery.
    recent = dict(current.get('recent', {}))
    if current:
        recent[current['operation']] = (current.get('issued', now), current['result'])
    record: dict[str, Any] = {
        'operation': cmd.operation_id.hex,
        'issued': cmd.issued,
        'recent': {key: pair for key, pair in recent.items() if pair[0] >= now - COMMAND_WINDOW},
    }
    if 'active_custom' in current:
        record['instance'] = current['instance']
        record['active_custom'] = current['active_custom']
    if cmd.action in {'apply', 'save_apply'}:
        record['deadline'] = now + RESTART_TIMEOUT
    return record


def handle(
    cmd: CoreConfigurationCommandRequest, master: str, opts: dict[str, Any]
) -> BridgeConfigurationCommandResponse | None:
    if cmd.master != master:
        return None
    reply = BridgeConfigurationCommandResponse(
        master=master, operation_id=cmd.operation_id, nonce=cmd.nonce, result='failed'
    )
    root = managed.ROOT
    try:
        with locked(root):
            # A queued delivery can expire while waiting for the previous operation.
            now = time.time()
            if abs(now - cmd.issued) > COMMAND_WINDOW:
                return None
            current = read(root / 'current', {})
            previous = prior_result(current, cmd, opts)
            if previous:
                reply.result = previous
                reply.snapshot = snapshot(opts, Sources())
                return reply
            record = new_receipt(cmd, current, now)
            try:
                reply.result = execute(cmd, opts, reply, record)
            except ValueError:
                reply.result = 'invalid'
            except Exception as exc:
                logger.warning('Configuration operation %s failed (%s)', cmd.operation_id, type(exc).__name__)
                reply.result = 'failed'
                reply.snapshot = None
            # Even a failed first read must consume the UUID and preserve the active overrides.
            write_receipt({**record, 'result': reply.result})
            logger.info('Configuration operation %s: %s', cmd.operation_id, reply.result)
            if reply.result == 'restarting':
                return RestartReceipt.model_validate(reply.model_dump())
    except Exception as exc:
        # A terminal result is only reliable once its receipt is durable.
        logger.warning('Configuration receipt %s unavailable (%s)', cmd.operation_id, type(exc).__name__)
        reply.result = 'unknown'
        reply.snapshot = None
    return reply
