from __future__ import annotations

import asyncio
import logging
import shlex
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
import redis
import salt.config
from pydantic import ValidationError
from saltbox_bridge_messages import ConfigurationValues, CoreConfigurationCommandRequest

from saltbox_bridge import configuration_control as control
from saltbox_bridge import managed
from saltbox_bridge.configuration import Sources, snapshot
from saltbox_bridge.event_bus.middlewares import RestartAfterReply
from saltbox_bridge.utils import salt_connector


@pytest.fixture
def lab(tmp_path, settings, monkeypatch):
    monkeypatch.delenv('SALTBOX_CONFIGURATION_CONTAINER', raising=False)
    main = tmp_path / 'master'
    main.write_text('id: test-master\nloop_interval: 60\n')
    opts = salt.config.master_config(str(main), exit_on_config_errors=True)
    state = SimpleNamespace(opts=opts, main=main, instance=[1, 123.0])
    monkeypatch.setattr(managed, 'instance', lambda pidfile: state.instance)
    state.command = CoreConfigurationCommandRequest(
        master='test',
        operation_id=uuid4(),
        nonce=uuid4(),
        issued=int(time.time()),
        action='save',
        managed=ConfigurationValues(salt={'loop_interval': 30}, bridge={'expire': 120}),
    )
    state.send = lambda: control.handle(state.command, 'test', state.opts)
    return state


def test_save_once_without_restart(lab, monkeypatch):
    def unexpected(*args):
        pytest.fail('Unexpected TLS check or repeat write')

    monkeypatch.setattr(control, 'check_redis', unexpected)
    first = lab.send()
    assert first.result == 'saved'
    monkeypatch.setattr(managed, 'save', unexpected)
    assert lab.send().snapshot == first.snapshot
    assert managed.read_yaml(managed.SALT_FILE) == {'loop_interval': 30, 'saltbox_bridge': {'expire': 120}}
    assert first.snapshot.saved.bridge['expire'] == 120
    assert first.snapshot.running.bridge['expire'] is None
    assert not first.snapshot.saved.custom


@pytest.mark.parametrize(
    ('key', 'interval'),
    [('loop_interval', 0.5), ('loop_interval', 2.5), ('loop_interval', 2**31), ('maintenance_interval', 0)],
)
def test_invalid_interval_rejected_before_write(lab, key, interval):
    lab.command.managed.salt[key] = interval
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_zero_delator_timeout_cannot_be_set(lab):
    lab.command.managed.bridge['delator_wait_time'] = 0
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_save_replaces_external_edit(lab):
    managed.SALT_FILE.write_text('loop_interval: 90')
    assert lab.send().result == 'saved'
    assert managed.read_yaml(managed.SALT_FILE)['loop_interval'] == 30


@pytest.mark.parametrize('changes', [{'environment': '"dev"'}, {'saltenv': '"base"', 'environment': '"dev"'}])
def test_legacy_environment_cannot_be_added(lab, changes):
    lab.command.managed.custom = changes
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_saltenv_respects_external_environment(lab):
    lab.main.write_text('environment: dev\n')
    lab.command.managed.custom = {'saltenv': 'null'}
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()
    lab.command.operation_id = uuid4()
    lab.command.managed.custom = {'saltenv': '"base"'}
    assert lab.send().result == 'saved'
    loaded = salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    assert loaded['environment'] == loaded['saltenv'] == 'base'


def test_ignored_legacy_override_can_be_removed(lab):
    from saltbox_bridge.additional_options import startup_options

    managed.SALT_FILE.write_text('saltenv: base\nenvironment: dev\n')
    startup_options.cache_clear()
    lab.opts = salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    current = snapshot(lab.opts, Sources())
    assert current.saved.custom['environment'] == '"dev"'
    assert 'environment' not in current.running.custom
    lab.command.managed.custom = {'saltenv': '"base"'}
    assert lab.send().result == 'saved'
    assert 'environment' not in managed.read_yaml(managed.SALT_FILE)


def test_external_change_during_preflight_wins(lab, monkeypatch):
    def external(*args):
        managed.SALT_FILE.write_text('loop_interval: 120')

    monkeypatch.setattr(control, 'check_deployment', external)
    reply = lab.send()
    assert reply.result == 'conflict' and reply.snapshot is None
    assert managed.SALT_FILE.read_text() == 'loop_interval: 120'


def test_container_ports(lab, monkeypatch):
    monkeypatch.setenv('SALTBOX_CONFIGURATION_CONTAINER', '1')
    lab.command.managed.salt['publish_port'] = 12345
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


@pytest.mark.parametrize('error_name', ['AuthenticationError', 'NoPermissionError'])
def test_tls_probe_accepts_redis_acl_response_without_credentials(lab, monkeypatch, error_name):
    def deny_ping(client):
        options = client.connection_pool.connection_kwargs
        assert not options.get('username') and not options.get('password')
        raise getattr(redis.exceptions, error_name)

    monkeypatch.setattr(redis.Redis, 'ping', deny_ping)
    managed.SALT_FILE.write_text('saltbox_bridge:\n  redis_ssl_cert_reqs: optional')
    lab.command.action = 'apply'
    lab.command.managed = snapshot(lab.opts, Sources()).managed
    assert lab.send().result == 'restarting'


def test_redis_unavailable_does_not_save(lab, monkeypatch):
    def offline(*args, **kwargs):
        raise redis.ConnectionError

    monkeypatch.setattr(redis, 'Redis', offline)
    lab.command.managed.bridge['redis_ssl_cert_reqs'] = 'optional'
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


@pytest.mark.parametrize('option', ['sshfs_sync_on', 'salt_conf_custom_sync_on'])
@pytest.mark.parametrize('action', ['save', 'apply', 'save_apply'])
def test_sync_requires_accessible_service(lab, monkeypatch, option, action):
    calls = []

    def offline(args, **kwargs):
        calls.append(args)
        assert kwargs['timeout'] <= 5 and '--list-only' in args
        raise subprocess.TimeoutExpired(args, 4)

    monkeypatch.setattr(subprocess, 'run', offline)
    lab.command.action = action
    if action == 'apply':
        managed.SALT_FILE.write_text(f'saltbox_bridge:\n  {option}: true')
        lab.command.managed = snapshot(lab.opts, Sources()).managed
    else:
        lab.command.managed.bridge[option] = True
    old = managed.overrides(managed.SALT_FILE)
    assert lab.send().result == 'invalid'
    assert len(calls) == 1 and managed.overrides(managed.SALT_FILE) == old


@pytest.mark.parametrize('pools', ['{}', '{"pool":{"worker_count":1}}'])
def test_invalid_worker_pools_never_activated(lab, pools):
    lab.command.action = 'save_apply'
    lab.command.managed.custom = {'worker_pools': pools}
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()
    assert managed.read(managed.ROOT / 'current')['result'] == 'invalid'


@pytest.mark.parametrize('action', ['save', 'save_apply', 'apply'])
def test_conflicting_worker_pools(lab, action):
    other = managed.SALT_FILE.with_name('before.conf')
    other.write_text('worker_pools:\n  one: {worker_count: 2, commands: ["*"]}')
    lab.command.action = action
    if action == 'apply':
        managed.SALT_FILE.write_text('worker_pools:\n  two: {worker_count: 2, commands: ["*"]}')
        lab.command.managed = ConfigurationValues(
            salt={}, bridge={}, custom={'worker_pools': '{"two":{"worker_count":2,"commands":["*"]}}'}
        )
        with pytest.raises(ValueError):
            salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    else:
        lab.command.managed.custom = {'worker_pools': '{"two":{"worker_count":2,"commands":["*"]}}'}
    old = managed.overrides(managed.SALT_FILE)
    assert lab.send().result == 'invalid'
    assert managed.overrides(managed.SALT_FILE) == old


def test_single_file_reload(lab, settings):
    lab.command.managed.salt['log_level'] = 'info'
    lab.command.managed.bridge['log_level'] = 'DEBUG'
    lab.command.managed.custom = {'discovery': 'true', 'nodegroups': '[{"group":"n*"}]'}
    assert lab.send().result == 'saved'
    lab.instance = [1, 124.0]
    opts = salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    settings.initialize(opts)
    from saltbox_bridge.additional_options import startup_options

    startup_options.cache_clear()
    fresh = snapshot(opts, Sources())
    assert fresh.running.custom == fresh.saved.custom == lab.command.managed.custom
    assert fresh.running.bridge['log_level'] == 'DEBUG'
    assert fresh.running.salt['log_level'] == 'info'
    assert fresh.running.bridge['expire'] == 120


@pytest.mark.parametrize(
    ('base', 'expected', 'result'),
    [(None, 'INFO', 'restarting'), ('WARNING', 'WARNING', 'restarting'), ('DEBUG', 'DEBUG', 'saved')],
)
def test_remove_bridge_log_level_override(lab, settings, base, expected, result):
    if base is not None:
        managed.BASE_FILE.write_text(managed.BASE_FILE.read_text() + f'log_level: {base}\n')
    managed.SALT_FILE.write_text('saltbox_bridge: {log_level: DEBUG}\n')
    lab.opts = salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    settings.initialize(lab.opts)

    lab.command.action = 'save_apply'
    lab.command.managed = ConfigurationValues(salt={}, bridge={})
    reply = lab.send()
    assert reply.result == result
    assert reply.snapshot.running.bridge['log_level'] == 'DEBUG'
    assert reply.snapshot.saved.bridge['log_level'] == expected
    assert 'log_level' not in reply.snapshot.managed.bridge


@pytest.mark.parametrize(('name', 'value'), [('saltbox_bridge', '{}'), ('discovery', '{"invalid":1}')])
def test_reserved_or_invalid_option(lab, name, value):
    lab.command.managed.custom = {name: value}
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


@pytest.mark.parametrize(
    ('name', 'value', 'error'),
    [
        ('loop_interval', '30', 'name is reserved or invalid'),
        ('extra_option', '[', 'value is not permitted'),
    ],
)
def test_invalid_command_option_is_rejected_before_dispatch(lab, name, value, error):
    body = lab.command.model_dump()
    body['managed']['custom'] = {name: value}
    with pytest.raises(ValidationError, match=error):
        CoreConfigurationCommandRequest.model_validate(body)
    assert not managed.SALT_FILE.exists()
    assert not (managed.ROOT / 'current').exists()


def test_command_size_limit_counts_all_encoded_values(lab):
    body = lab.command.model_dump()
    # JSON string quotes count toward the total. Each value stays below 16 KiB.
    custom = {f'option_{i}': '"' + 'a' * 14998 + '"' for i in range(8)}
    custom['last_option'] = '"' + 'a' * 11070 + '"'
    body['managed']['custom'] = custom
    assert sum(len(v.encode()) for v in custom.values()) == 128 * 1024
    CoreConfigurationCommandRequest.model_validate(body)
    custom['last_option'] = '"' + 'a' * 11071 + '"'
    with pytest.raises(ValidationError, match='exceeds 128 KiB'):
        CoreConfigurationCommandRequest.model_validate(body)
    assert not managed.SALT_FILE.exists()
    assert not (managed.ROOT / 'current').exists()


def test_disk_failure_does_not_schedule_restart(lab, monkeypatch, caplog):
    def fail(*args):
        managed.SALT_FILE.write_text('partial')
        raise OSError('private-marker')

    lab.command.action = 'save_apply'
    monkeypatch.setattr(managed, 'save', fail)
    reply = lab.send()
    assert reply.result == 'failed' and reply.snapshot is None
    assert managed.SALT_FILE.read_text() == 'partial'
    assert 'private-marker' not in caplog.text
    assert any(r.levelno == logging.ERROR and str(lab.command.operation_id) in r.message for r in caplog.records)
    assert not isinstance(reply, control.RestartReceipt)


@pytest.mark.parametrize('action', ['save', 'save_apply'])
@pytest.mark.parametrize(('module', 'function'), [(managed, 'save'), (managed, 'instance'), (control, 'snapshot')])
def test_redelivery_after_transient_error_does_not_execute_again(lab, monkeypatch, action, module, function):
    lab.command.action = action
    with monkeypatch.context() as patch:

        def fail(*args):
            raise OSError

        patch.setattr(module, function, fail)
        assert lab.send().result == 'failed'
    lab.command.nonce = uuid4()
    duplicate = lab.send()
    assert duplicate.result == 'failed'
    assert not isinstance(duplicate, control.RestartReceipt)
    assert not managed.SALT_FILE.exists()
    lab.command.operation_id = uuid4()
    assert lab.send().result == ('saved' if action == 'save' else 'restarting')


@pytest.mark.parametrize('operation', ['read', 'write'])
def test_unavailable_receipt_is_unknown_and_does_not_restart(lab, monkeypatch, operation, caplog):
    lab.command.action = 'save_apply'
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise OSError

        patch.setattr(control, operation, fail)
        assert lab.send().result == 'unknown'
        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        if operation == 'write':
            assert any(lab.command.operation_id.hex in r.message for r in errors)
        else:
            assert not errors
        assert not managed.SALT_FILE.exists()
    lab.command.action = 'save_apply'
    lab.command.operation_id = uuid4()
    assert lab.send().result == 'restarting'


@pytest.mark.parametrize('container', [True, False])
def test_native_restart_once_after_publication(lab, settings, monkeypatch, container):
    calls = []
    lab.command.action = 'save_apply'
    monkeypatch.setenv('SALTBOX_CONFIGURATION_CONTAINER', '1' if container else '')
    monkeypatch.setattr(control.os, 'kill', lambda pid, sig: calls.append((pid, sig)))
    monkeypatch.setattr(control.subprocess, 'run', lambda argv, **kw: calls.append(argv))
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: lab.send(), range(2)))
    assert not calls and [r.result for r in replies] == ['restarting', 'restarting']

    async def publish(msg):
        await asyncio.sleep(0)
        calls.append('published')

    for reply in replies:
        asyncio.run(RestartAfterReply().publish_scope(publish, reply))
    action = (
        (1, signal.SIGTERM) if container else ['/usr/bin/systemctl', '--no-block', 'restart', 'salt-master.service']
    )
    assert calls.count(action) == 1 and calls[0] == 'published'
    # Reloading the Bridge engine with the same master cannot acknowledge the restart.
    settings.initialize(lab.opts)
    assert lab.send().result == 'restarting'
    lab.instance = [1, 124.0]
    lab.opts = salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    settings.initialize(lab.opts)
    confirmed = lab.send()
    assert confirmed.result == 'applied'
    assert confirmed.snapshot.running.salt['loop_interval'] == 30
    assert confirmed.snapshot.running.bridge['expire'] == 120


def test_failed_publication_never_restarts(lab):
    lab.command.action = 'save_apply'
    reply = lab.send()

    async def fail(msg):
        await asyncio.sleep(0)
        raise OSError

    with pytest.raises(OSError):
        asyncio.run(RestartAfterReply().publish_scope(fail, reply))
    assert lab.send().result == 'failed'


def test_failed_restart_keeps_saved_settings(lab, monkeypatch):
    lab.command.action = 'save_apply'
    lab.send()

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(control.subprocess, 'run', denied)
    control.restart_master(lab.command.operation_id.hex, published=True)
    assert lab.send().result == 'failed'
    assert managed.overrides(managed.SALT_FILE)['loop_interval'] == 30


def test_first_save_uses_private_file_and_ignores_experimental_inputs(lab):
    managed.ROOT.mkdir()
    legacy = managed.ROOT / 'salt.conf'
    legacy.write_text('worker_threads: 10')
    assert lab.send().result == 'saved'
    assert managed.SALT_FILE.stat().st_mode & 0o777 == 0o600
    assert 'worker_threads' not in managed.read_yaml(managed.SALT_FILE)
    assert legacy.read_text() == 'worker_threads: 10'
    assert not (managed.ROOT / 'migrated').exists()


def test_recent_uuids_share_one_receipt_and_expire_by_issue_time(lab, monkeypatch):
    stamp = lab.command.issued
    monkeypatch.setattr(time, 'time', lambda: stamp)
    first = lab.command.model_copy(deep=True)
    assert lab.send().result == 'saved'
    lab.command.operation_id = uuid4()
    lab.command.managed.salt['loop_interval'] = 35
    assert lab.send().result == 'saved'
    second = lab.command
    lab.command = first
    assert lab.send().result == 'saved'
    assert managed.read_yaml(managed.SALT_FILE)['loop_interval'] == 35
    assert not list(managed.ROOT.glob('op*'))
    stamp += control.COMMAND_WINDOW
    assert lab.send().result == 'saved'
    stamp += 1
    assert lab.send() is None
    lab.command = second.model_copy(update={'operation_id': uuid4(), 'issued': stamp})
    assert lab.send().result == 'saved'
    assert managed.read(managed.ROOT / 'current')['recent'] == {}


@pytest.mark.parametrize(
    ('option', 'name', 'source'),
    [
        ('sshfs_sync_on', 'sshfs', 'sshfs_source'),
        ('salt_conf_custom_sync_on', 'salt_conf', 'salt_conf_custom_source'),
    ],
)
def test_probe_uses_sync_pillar_paths_without_creating_keys(lab, settings, monkeypatch, option, name, source):
    pillar = settings.SETTINGS.sync_pillar()
    lab.command.managed.bridge[option] = True
    run = []

    def probe(args, **kwargs):
        run.append(args)
        ssh = shlex.split(args[args.index('-e') + 1])
        known_hosts = f'-oUserKnownHostsFile=/dev/null "{pillar["ssh_dir"]}/known_hosts"'
        assert known_hosts in ssh
        assert '-oIdentitiesOnly=yes' in ssh
        assert f'-oIdentityFile="{pillar[name + "_privkey"]}"' in ssh
        assert ssh[ssh.index('-p') + 1] == str(pillar[f'{name}_port'])
        assert args[-1] == f'{pillar[name + "_user"]}@{pillar[name + "_server"]}:{pillar[source]}'

    monkeypatch.setattr(subprocess, 'run', probe)
    assert lab.send().result == 'saved'
    assert len(run) == 1
    assert not settings.SETTINGS.ssh_dir.exists()


def test_only_engine_start_creates_key_directories(lab, settings, monkeypatch, tmp_path):
    keys = []
    monkeypatch.setattr(settings, 'ensure_ssh_key', keys.append)
    settings.initialize(lab.opts)
    pillar = settings.SETTINGS.sync_pillar()
    assert not keys and not (tmp_path / 'ssh').exists()
    settings.initialize(lab.opts, engine=True)
    for service in ('sshfs', 'salt_conf'):
        key = tmp_path / 'ssh' / f'{service}_ed25519'
        assert key in keys
        assert pillar[f'{service}_privkey'] == str(key)
        assert pillar[f'{service}_pubkey'] == str(key.with_suffix('.pub'))
    for folder in ('ssh', 'gpg'):
        assert (tmp_path / folder).stat().st_mode & 0o777 == 0o700


def test_merge_preserves_only_managed_keys(lab):
    other = managed.SALT_FILE.with_name('before.conf')
    other.write_text('test_values: {other: keep}\ntest_list: [first, second]\n')
    lab.command.managed.custom = {'test_values': '{"mine":2}', 'test_list': '["second","third"]'}
    reply = lab.send()
    assert reply.result == 'saved'
    loaded = salt.config.master_config(str(lab.main), exit_on_config_errors=True)
    effective = Sources().get_effective_config(lab.main)
    assert loaded['test_values'] == effective['test_values'] == {'other': 'keep', 'mine': 2}
    assert loaded['test_list'] == effective['test_list'] == ['first', 'second', 'third']
    assert reply.snapshot.saved.custom == lab.command.managed.custom


@pytest.mark.parametrize('before, desired', [('1', '[true]'), ('[1]', '[[true]]')])
def test_salt_list_merge_does_not_confuse_boolean_and_integer(lab, before, desired):
    managed.SALT_FILE.with_name('before.conf').write_text(f'test_list: [{before}]')
    lab.command.managed.custom = {'test_list': desired}
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_explicit_include_must_not_reorder_a_list(lab):
    lab.main.write_text('include: last.yml')
    lab.main.with_name('last.yml').write_text('test_list: [second, first]')
    lab.command.managed.custom = {'test_list': '["first","second"]'}
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_preserve_other_bridge_settings_from_master(lab):
    lab.main.write_text('saltbox_bridge: {expire: 123}')
    lab.command.managed.bridge = {'log_level': 'DEBUG'}
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_preflight_validates_the_new_installation_endpoints(lab, monkeypatch):
    managed.BASE_FILE.write_text(managed.BASE_FILE.read_text().replace('example.invalid', 'new.invalid'))
    lab.command.managed.bridge['sshfs_sync_on'] = True

    def offline(pillar, name, source):
        assert pillar[f'{name}_server'] == 'new.invalid'
        raise ValueError

    monkeypatch.setattr(control, 'check_sync', offline)
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


@pytest.mark.parametrize('option', ['sshfs_sync_on', 'salt_conf_custom_sync_on'])
def test_block_synchronizing_a_shared_directory_with_itself(lab, monkeypatch, option):
    monkeypatch.setenv('SALTBOX_SHARED_STORAGE', '1')
    lab.command.managed.bridge[option] = True
    monkeypatch.setattr(control, 'check_sync', lambda *_: pytest.fail('must not contact the shared directory'))
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_expired_reply_cannot_restart(lab, monkeypatch):
    lab.command.action = 'save_apply'
    receipt = lab.send()
    assert receipt.result == 'restarting'
    deadline = managed.read(managed.ROOT / 'current')['deadline']
    monkeypatch.setattr(time, 'time', lambda: deadline)
    monkeypatch.setattr(subprocess, 'run', lambda *_a, **_k: pytest.fail('late restart'))
    control.restart_master(lab.command.operation_id.hex, published=True)
    assert managed.read(managed.ROOT / 'current')['result'] == 'unknown'


def test_reject_hardlinked_managed_file(lab):
    managed.SALT_FILE.write_text('loop_interval: 60')
    backup = managed.SALT_FILE.with_suffix('.bak')
    backup.hardlink_to(managed.SALT_FILE)
    lab.command.action = 'save_apply'
    assert lab.send().result == 'invalid'
    assert backup.read_text() == 'loop_interval: 60'


@pytest.mark.parametrize(('interface', 'host'), [('127.0.0.1', '127.0.0.1'), ('::1', '[::1]')])
def test_configured_transport_uses_salt_master_address(tmp_path, monkeypatch, interface, host):
    (tmp_path / '.root_key').write_text('test')
    opts = {'cachedir': str(tmp_path), 'transport': 'tcp', 'interface': interface, 'ret_port': 4516}
    monkeypatch.setattr(salt_connector.ReqChannel, 'factory', lambda *args, **kwargs: kwargs['master_uri'])

    connection = salt_connector.SaltConnector(opts, redis.Redis())

    assert connection.channel == f'tcp://{host}:4516'


@pytest.mark.parametrize('name,value', [('presence_events', False), ('minion_data_cache', False), ('transport', 'tcp')])
def test_protected_options(lab, name, value):
    lab.command.managed.salt[name] = value
    assert lab.send().result == 'invalid'
    assert not managed.SALT_FILE.exists()


def test_override_reset_restores_inheritance_without_restart(lab):
    base = lab.main.read_bytes()
    lab.command.managed = ConfigurationValues(salt={'loop_interval': 60}, bridge={})
    assert lab.send().snapshot.managed.salt == {'loop_interval': 60}
    lab.command.operation_id = uuid4()
    lab.command.action = 'save_apply'
    lab.command.managed = ConfigurationValues(salt={}, bridge={})
    reply = lab.send()
    assert reply.result == 'saved'
    assert reply.snapshot.saved.salt['loop_interval'] == 60
    assert reply.snapshot.managed.salt == {}
    assert lab.main.read_bytes() == base
    lab.main.write_text('loop_interval: 90\n')
    assert snapshot(lab.opts, Sources()).saved.salt['loop_interval'] == 90


def test_previous_protocol_is_invalid(lab):
    body = lab.command.model_dump()
    body['changes'] = body.pop('managed')
    body['expected'] = '0' * 64
    with pytest.raises(ValueError):
        CoreConfigurationCommandRequest.model_validate(body)
    assert not managed.SALT_FILE.exists()
