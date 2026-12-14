from __future__ import annotations

import signal
import sys
import time
from uuid import uuid4

import pytest
from saltbox_bridge_messages import (
    ConfigurationValues,
    ControllerConfiguration,
    CoreConfigurationCommandRequest,
    fingerprint,
)

from saltbox_bridge import configuration_control as control
from saltbox_bridge import managed
from saltbox_bridge.managed import overrides, write


@pytest.fixture
def lab(tmp_path, monkeypatch):
    root = tmp_path / 'configuration'
    root.mkdir()
    monkeypatch.setattr(managed, 'SALT_FILE', root / 'salt.conf')
    monkeypatch.setattr(managed, 'BRIDGE_FILE', root / 'bridge.conf')
    monkeypatch.setattr(managed, 'ROOT', root)

    def snapshot(master, opts):
        return ControllerConfiguration(
            salt_version='3008.5',
            bridge_version='0.4.0',
            saved=ConfigurationValues(salt=overrides(managed.SALT_FILE), bridge=overrides(managed.BRIDGE_FILE)),
            running=ConfigurationValues(salt={}, bridge={}),
        )

    monkeypatch.setattr(control, 'snapshot', snapshot)
    command = CoreConfigurationCommandRequest(
        master='test',
        operation_id=uuid4(),
        nonce=uuid4(),
        issued=int(time.time()),
        action='save',
        expected=fingerprint(snapshot('test', {})),
        changes=ConfigurationValues(salt={'loop_interval': 30}, bridge={'expire': None}),
    )
    return root, command


def test_target_expiry_and_replay(lab):
    root, command = lab
    assert control.handle(command, 'wrong', {}) is None
    expired = command.model_copy(update={'issued': int(time.time()) - 64})
    assert control.handle(expired, 'test', {}) is None
    for _ in range(2):
        receipt = control.handle(command, 'test', {})
        assert receipt and receipt.result == 'saved'
    assert overrides(managed.BRIDGE_FILE) == {'expire': None}
    assert not (root / 'restart').exists()
    assert overrides(managed.SALT_FILE) == {'loop_interval': 30}


@pytest.mark.parametrize('interval', [0.5, 2.5, 2**31])
def test_invalid_interval_rejected_before_write(lab, interval):
    root, command = lab
    command.changes.salt['loop_interval'] = interval
    assert control.handle(command, 'test', {}).result == 'invalid'
    assert not managed.SALT_FILE.exists()
    assert not (root / 'restart').exists()


def test_external_change_wins(lab):
    _, command = lab
    write(managed.SALT_FILE, {'loop_interval': 90})
    assert control.handle(command, 'test', {}).result == 'conflict'
    assert overrides(managed.SALT_FILE) == {'loop_interval': 90}


def test_container_ports(lab, monkeypatch):
    _, command = lab
    monkeypatch.setenv('SALTBOX_CONFIGURATION_CONTAINER', '1')
    command.changes.salt['publish_port'] = 12345
    assert control.handle(command, 'test', {'publish_port': 4505}).result == 'invalid'
    assert not managed.SALT_FILE.exists()


@pytest.mark.parametrize('error_name', ['AuthenticationError', 'NoPermissionError'])
def test_tls_probe_accepts_redis_acl_response_without_credentials(lab, monkeypatch, error_name):
    from types import SimpleNamespace

    import redis

    root, command = lab
    settings = SimpleNamespace(
        redis_ssl_use=True, redis_host='test', redis_port=6379, redis_ssl_cert_reqs='required', redis_ssl_ca_certs=None
    )
    monkeypatch.setitem(sys.modules, 'saltbox_bridge.config', SimpleNamespace(SETTINGS=settings))

    def deny_ping(client):
        options = client.connection_pool.connection_kwargs
        assert not options.get('username') and not options.get('password')
        raise getattr(redis.exceptions, error_name)

    monkeypatch.setattr(redis.Redis, 'ping', deny_ping)
    write(managed.BRIDGE_FILE, {'redis_ssl_use': True})
    command.action = 'apply'
    command.changes = ConfigurationValues(salt={}, bridge={})
    command.expected = fingerprint(control.snapshot('test', {}))
    assert control.handle(command, 'test', {}).result == 'restarting'
    assert (root / 'restart').exists()


def test_redis_unavailable_does_not_save(lab, monkeypatch):
    from types import SimpleNamespace

    import redis

    root, command = lab
    settings = SimpleNamespace(
        redis_ssl_use=True, redis_host='test', redis_port=6379, redis_ssl_cert_reqs='required', redis_ssl_ca_certs=None
    )
    monkeypatch.setitem(sys.modules, 'saltbox_bridge.config', SimpleNamespace(SETTINGS=settings))

    def offline(*args, **kwargs):
        raise redis.exceptions.ConnectionError

    monkeypatch.setattr(redis, 'Redis', offline)
    command.changes.bridge['redis_ssl_cert_reqs'] = 'required'
    assert control.handle(command, 'test', {}).result == 'invalid'
    assert not managed.SALT_FILE.exists()
    assert not (root / 'restart').exists()


@pytest.mark.parametrize('pools', ['{}', '{"pool":{"worker_count":1}}'])
def test_invalid_worker_pools_never_activated(lab, pools):
    root, cmd = lab
    cmd.action = 'save_apply'
    cmd.changes.custom = {'worker_pools': pools}
    assert control.handle(cmd, 'test', {}).result == 'invalid'
    assert not managed.SALT_FILE.exists()
    assert not (root / 'restart').exists()
    assert not (root / cmd.operation_id.hex).exists()


def test_partial_save_preserves_previous_file(lab, monkeypatch):
    _, cmd = lab
    managed.SALT_FILE.write_text('loop_interval: 60')
    cmd.expected = fingerprint(control.snapshot('test', {}))
    original = managed.atomic_write

    def fail_bridge(path, data):
        if path == managed.BRIDGE_FILE:
            raise OSError
        original(path, data)

    monkeypatch.setattr(managed, 'atomic_write', fail_bridge)
    assert control.handle(cmd, 'test', {}).result == 'failed'
    assert managed.SALT_FILE.read_text() == 'loop_interval: 60'
    assert not managed.BRIDGE_FILE.exists()


def test_restart_requires_new_engine(lab, monkeypatch):
    root, cmd = lab
    cmd.action = 'save_apply'
    assert control.handle(cmd, 'test', {}).result == 'restarting'
    control.confirm_restart()
    cmd.action = 'status'
    assert control.handle(cmd, 'test', {}).result == 'restarting'
    monkeypatch.setattr(control, 'BOOT_ID', 'new')
    control.confirm_restart()
    assert control.handle(cmd, 'test', {}).result == 'applied'
    assert not (root / 'restart').exists()


@pytest.mark.parametrize('container', [True, False])
def test_native_restart(lab, monkeypatch, container):
    _, cmd = lab
    cmd.action = 'save_apply'
    assert control.handle(cmd, 'test', {}).result == 'restarting'
    calls = []
    monkeypatch.setenv('SALTBOX_CONFIGURATION_CONTAINER', '1' if container else '')
    monkeypatch.setattr(control.os, 'kill', lambda pid, sig: calls.append((pid, sig)))
    monkeypatch.setattr(control.subprocess, 'run', lambda argv, **kw: calls.append(argv))
    control.restart_master('op' + cmd.operation_id.hex)
    assert calls == (
        [(1, signal.SIGTERM)] if container else [['/usr/bin/systemctl', '--no-block', 'restart', 'salt-master.service']]
    )


def test_failed_restart_keeps_saved_settings(lab, monkeypatch):
    _, cmd = lab
    cmd.action = 'save_apply'
    control.handle(cmd, 'test', {})
    monkeypatch.delenv('SALTBOX_CONFIGURATION_CONTAINER', raising=False)

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(control.subprocess, 'run', denied)
    control.restart_master('op' + cmd.operation_id.hex)
    cmd.action = 'status'
    assert control.handle(cmd, 'test', {}).result == 'failed'
    assert overrides(managed.SALT_FILE)['loop_interval'] == 30


def test_restart_checks_ports_from_other_salt_files(lab, monkeypatch):
    root, command = lab
    monkeypatch.setenv('SALTBOX_CONFIGURATION_CONTAINER', '1')
    original = control.snapshot

    def external_port(master, opts):
        current = original(master, opts)
        current.saved.salt['publish_port'] = 4605
        return current

    monkeypatch.setattr(control, 'snapshot', external_port)
    opts = {'publish_port': 4505}
    command.expected = fingerprint(external_port('test', opts))
    command.action = 'save_apply'
    assert control.handle(command, 'test', opts).result == 'invalid'
    assert not (root / 'restart').exists()
    assert not managed.SALT_FILE.exists()
