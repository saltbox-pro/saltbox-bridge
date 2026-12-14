from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from saltbox_bridge_messages.configuration import ConfigurationValues, ControllerConfiguration
from saltbox_bridge_messages.configuration_command import ConfigurationCommand, fingerprint

from saltbox_bridge import configuration_control as control
from saltbox_bridge import master_supervisor as supervisor
from saltbox_bridge.managed import activate, create_generation, provision, read, write


@pytest.fixture
def lab(tmp_path, monkeypatch):
    root = tmp_path / 'configuration'
    provision(root, tmp_path / 'managed.conf')
    key = tmp_path / 'key'
    key.write_bytes(os.urandom(32))
    monkeypatch.setattr(control, 'ROOT', root)
    monkeypatch.setattr(control, 'KEY', key)
    monkeypatch.setenv('SALTBOX_CONFIGURATION_BOOT', 'test')

    def snapshot(master, opts):
        return ControllerConfiguration(
            salt_version='3008.5',
            bridge_version='0.4.0',
            saved=ConfigurationValues(
                salt=read(root / 'current' / 'salt.conf'), bridge=read(root / 'current' / 'bridge.json')
            ),
            running=ConfigurationValues(salt={}, bridge={}),
        )

    monkeypatch.setattr(control, 'snapshot', snapshot)
    command = ConfigurationCommand(
        master='test',
        operation_id=uuid4(),
        nonce=uuid4(),
        issued=int(time.time()),
        action='save',
        expected=fingerprint(snapshot('test', {})),
        changes=ConfigurationValues(salt={'loop_interval': 30}, bridge={'expire': None}),
    )
    command.sign(key.read_bytes())
    return root, command, key.read_bytes()


def test_signature_and_replay(lab):
    root, command, key = lab
    assert control.handle(command, 'wrong', {}) is None
    tampered = command.model_copy(update={'action': 'apply'})
    assert control.handle(tampered, 'test', {}) is None
    expired = command.model_copy(update={'issued': int(time.time()) - 64})
    expired.sign(key)
    assert control.handle(expired, 'test', {}) is None
    for _ in range(2):
        receipt = control.handle(command, 'test', {})
        assert receipt and receipt.verified(key) and receipt.result == 'saved'
    assert read(root / 'current' / 'bridge.json') == {'expire': None}
    assert not (root / 'restart').exists()
    assert read(root / 'initial' / 'salt.conf') == {}


@pytest.mark.parametrize('interval', [0.5, 2.5, 2**31])
def test_invalid_interval_rejected_before_write(lab, interval):
    root, command, key = lab
    command.changes.salt['loop_interval'] = interval
    command.sign(key)
    assert control.handle(command, 'test', {}).result == 'invalid'
    assert (root / 'current').readlink() == Path('initial')
    assert not (root / 'restart').exists()


def test_external_change_wins(lab):
    root, command, _ = lab
    write(root / 'current' / 'salt.conf', {'loop_interval': 90})
    assert control.handle(command, 'test', {}).result == 'conflict'
    assert read(root / 'current' / 'salt.conf') == {'loop_interval': 90}


def test_container_ports(lab, monkeypatch):
    root, command, key = lab
    monkeypatch.setenv('SALTBOX_CONFIGURATION_CONTAINER', '1')
    command.changes.salt['publish_port'] = 12345
    command.sign(key)
    assert control.handle(command, 'test', {'publish_port': 4505}).result == 'invalid'
    assert (root / 'current').readlink() == Path('initial')


@pytest.mark.parametrize('bad_snapshot', [False, True])
def test_failed_child_recovers_once(lab, monkeypatch, bad_snapshot):
    root, _, _ = lab
    create_generation(root, 'broken', {'salt': {}, 'bridge': {}})
    activate(root, 'broken')
    write(root / 'restart', {'generation': 'broken', 'operation': 'optest'})
    script = root / 'child.py'
    script.write_text(f"""
import os,json,time
from pathlib import Path
root=Path(__file__).parent
generation=(root/'current').readlink().name
with (root/'attempts').open('a') as log:
    log.write(generation+' ')
if generation=='broken':
    if {bad_snapshot}:
        (root/'invalid').write_text(json.dumps(os.environ['SALTBOX_CONFIGURATION_BOOT']))
        time.sleep(2)
    raise SystemExit(1)
(root/'ready').write_text(json.dumps(os.environ['SALTBOX_CONFIGURATION_BOOT']))
time.sleep(1)
""")
    monkeypatch.setattr(signal, 'signal', lambda *args: None)
    supervisor.supervise([sys.executable, str(script)], root)
    assert (root / 'attempts').read_text() == 'broken initial '
    assert read(root / 'optest') == 'rolled_back'
    assert not (root / 'restart').exists()


@pytest.mark.parametrize('error_name', ['AuthenticationError', 'NoPermissionError'])
def test_tls_probe_accepts_redis_acl_response_without_credentials(lab, monkeypatch, error_name):
    from types import SimpleNamespace

    import redis

    root, command, key = lab
    settings = SimpleNamespace(
        redis_ssl_use=True, redis_host='test', redis_port=6379, redis_ssl_cert_reqs='required', redis_ssl_ca_certs=None
    )
    monkeypatch.setitem(sys.modules, 'saltbox_bridge.config', SimpleNamespace(SETTINGS=settings))

    def deny_ping(client):
        options = client.connection_pool.connection_kwargs
        assert not options.get('username') and not options.get('password')
        raise getattr(redis.exceptions, error_name)

    monkeypatch.setattr(redis.Redis, 'ping', deny_ping)
    write(root / 'initial' / 'bridge.json', {'redis_ssl_use': True})
    command.action = 'apply'
    command.changes = ConfigurationValues(salt={}, bridge={})
    command.expected = fingerprint(control.snapshot('test', {}))
    command.sign(key)
    assert control.handle(command, 'test', {}).result == 'restarting'
    assert (root / 'restart').exists()


def test_redis_unavailable_does_not_save(lab, monkeypatch):
    from types import SimpleNamespace

    import redis

    root, command, key = lab
    settings = SimpleNamespace(
        redis_ssl_use=True, redis_host='test', redis_port=6379, redis_ssl_cert_reqs='required', redis_ssl_ca_certs=None
    )
    monkeypatch.setitem(sys.modules, 'saltbox_bridge.config', SimpleNamespace(SETTINGS=settings))

    def offline(*args, **kwargs):
        raise redis.exceptions.ConnectionError

    monkeypatch.setattr(redis, 'Redis', offline)
    command.changes.bridge['redis_ssl_cert_reqs'] = 'required'
    command.sign(key)
    assert control.handle(command, 'test', {}).result == 'invalid'
    assert (root / 'current').readlink() == Path('initial')
    assert not (root / 'restart').exists()


@pytest.mark.parametrize('outcome', ['recovered', 'both_stuck', 'redis_delayed'])
def test_restart_deadline_and_recovery(lab, monkeypatch, outcome):
    from unittest.mock import Mock

    root, _, _ = lab
    create_generation(root, 'candidate', {'salt': {}, 'bridge': {}})
    activate(root, 'candidate')
    write(root / 'restart', {'generation': 'candidate', 'operation': 'optest'})
    write(root / 'optest', 'restarting')
    write(root / 'ready', 'stale-boot')
    write(root / 'engine', 'stale-boot')
    attempts = []
    clock = 0.0

    def start(_command, *, env, start_new_session):
        assert start_new_session
        generation = (root / 'current').readlink().name
        attempts.append(generation)
        assert len(attempts) <= 2
        boot = env['SALTBOX_CONFIGURATION_BOOT']
        child = Mock()
        child.wait.return_value = -15
        started = clock

        def poll():
            if outcome == 'redis_delayed' and clock == 0:
                write(root / 'engine', boot)
            if outcome == 'redis_delayed' and clock > 121 and read(root / 'ready') != boot:
                assert not (root / 'restart').exists()
                assert read(root / 'optest') == 'unknown'
                write(root / 'ready', boot)
            elif generation == 'initial' and outcome == 'recovered':
                write(root / 'ready', boot)
            if read(root / 'optest') in {'applied', 'rolled_back'}:
                return 1
            assert clock - started < 125, 'startup was never bounded'
            return None

        child.poll.side_effect = poll
        return child

    def sleep(delay):
        nonlocal clock
        clock += delay

    monkeypatch.setattr(signal, 'signal', lambda *args: None)
    monkeypatch.setattr(supervisor.subprocess, 'Popen', start)
    monkeypatch.setattr(supervisor.time, 'monotonic', lambda: clock)
    monkeypatch.setattr(supervisor.time, 'sleep', sleep)
    assert supervisor.supervise(['test-only'], root) != 0
    assert not (root / 'restart').exists()
    if outcome == 'redis_delayed':
        assert attempts == ['candidate']
        assert read(root / 'optest') == 'applied'
    else:
        assert attempts == ['candidate', 'initial']
        assert read(root / 'optest') == ('failed' if outcome == 'both_stuck' else 'rolled_back')


def test_status_during_delayed_redis_reconnect(lab):
    root, cmd, key = lab
    operation = 'op' + cmd.operation_id.hex
    request = {'generation': 'initial', 'operation': operation}
    write(root / 'restart', request)
    write(root / 'engine', 'test')
    assert supervisor.check_local_start(root, 'test', request)
    assert not (root / 'restart').exists()
    cmd.action = 'status'
    cmd.changes = ConfigurationValues(salt={}, bridge={})
    cmd.sign(key)
    assert control.handle(cmd, 'test', {}).result == 'restarting'
    supervisor.confirm_start(root, 'initial', request)
    assert control.handle(cmd, 'test', {}).result == 'applied'


@pytest.mark.parametrize('pools', ['{}', '{"pool":{"worker_count":1}}'])
def test_invalid_worker_pools_never_activated(lab, pools):
    root, cmd, key = lab
    cmd.action = 'save_apply'
    cmd.changes.custom = {'worker_pools': pools}
    cmd.sign(key)
    assert control.handle(cmd, 'test', {}).result == 'invalid'
    assert (root / 'current').readlink().name == 'initial'
    assert not (root / 'restart').exists()
    assert not (root / cmd.operation_id.hex).exists()


def test_candidate_must_match_before_promotion(lab):
    root, cmd, _ = lab
    assert control.handle(cmd, 'test', {}).result == 'saved'
    assert not control.validate_startup('test', {})
    assert read(root / 'invalid') == 'test'
    assert read(root / 'good', 'initial') == 'initial'


def test_recovery_requires_signed_rollback_and_unreadable_snapshot(lab, monkeypatch):
    root, cmd, key = lab
    assert control.handle(cmd, 'test', {}).result == 'saved'
    cmd.changes = ConfigurationValues(salt={}, bridge={})
    cmd.action = 'rollback'
    cmd.operation_id = uuid4()
    cmd.expected = 'recover-unreadable'
    cmd.sign(key)
    assert control.handle(cmd, 'test', {}).result == 'conflict'

    def broken(*_args):
        raise ValueError

    monkeypatch.setattr(control, 'snapshot', broken)
    cmd.operation_id = uuid4()
    cmd.expected = 'stale'
    cmd.sign(key)
    assert control.handle(cmd, 'test', {}).result == 'invalid'
    cmd.operation_id = uuid4()
    cmd.expected = 'recover-unreadable'
    cmd.sign(key)
    result = control.handle(cmd, 'test', {})
    assert result.result == 'restarting' and result.snapshot is None
    assert read(root / 'restart')['generation'] == 'initial'
