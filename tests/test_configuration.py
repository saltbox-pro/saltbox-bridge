from __future__ import annotations

from pathlib import Path

import pytest
import salt.config
from saltbox_bridge_messages import BridgeConfigurationResponse

from saltbox_bridge.configuration import Sources, collect_configuration, select_values, snapshot


def test_read_only_snapshot(tmp_path, settings):
    path = tmp_path / 'master'
    path.write_text('presence_events: true\nloop_interval: 120\nsecret: private-marker\n')
    opts = {'conf_file': str(path), 'presence_events': False, 'loop_interval': 60, 'secret': 'private-marker'}
    reply = collect_configuration('test', opts)
    assert 'private-marker' not in reply.model_dump_json()
    assert BridgeConfigurationResponse.model_validate_json(reply.model_dump_json()) == reply
    assert reply.configuration
    assert reply.configuration.running.salt == {'loop_interval': 60, 'presence_events': False}
    expected = {'expire': None, 'sshfs_sync_on': False, 'log_level': 'INFO'}
    assert expected.items() <= reply.configuration.running.bridge.items()
    assert reply.configuration.saved.salt['loop_interval'] == 120
    assert 'log_level' not in reply.configuration.saved.bridge


def test_include_precedence_matches_salt(tmp_path, settings):
    path = tmp_path / 'master'
    path.write_text('id: test-master\ninclude: extra.conf\nworker_threads: 2\npeer: {test: []}\n')
    folder = tmp_path / 'master.d'
    (folder / 'a.conf').write_text('loop_interval: 120\n')
    (folder / 'b.conf').write_text('loop_interval: 80\n')
    (tmp_path / 'extra.conf').write_text('include: nested.conf\n')
    (tmp_path / 'nested.conf').write_text('loop_interval: 90.5\npresence_events: false\n')
    expected = salt.config.master_config(str(path), exit_on_config_errors=True)
    actual = select_values(Sources().effective(path), settings.SETTINGS)
    assert actual == select_values(expected, settings.SETTINGS)
    assert actual.salt['loop_interval'] == pytest.approx(90.5)
    assert actual.salt['presence_events'] is False
    assert actual.salt['worker_threads'] == 3


@pytest.mark.parametrize('pattern', ['missing.conf', 'local/*.conf'])
def test_unmatched_include_matches_salt_and_detects_new_file(tmp_path, settings, pattern):
    path = tmp_path / 'master'
    path.write_text(f'id: test-master\ninclude: {pattern}\nloop_interval: 95\n')
    sources = Sources()
    expected = salt.config.master_config(str(path), exit_on_config_errors=True)
    assert sources.effective(path)['loop_interval'] == expected['loop_interval'] == 95
    assert sources.unchanged()
    extra = tmp_path / pattern.replace('*', 'new')
    extra.parent.mkdir(exist_ok=True)
    extra.write_text('loop_interval: 70\n')
    assert not sources.unchanged()
    assert Sources().effective(path)['loop_interval'] == 70


@pytest.mark.parametrize('pattern', ['null', "''", '[]'])
def test_empty_include_matches_salt(tmp_path, settings, pattern):
    path = tmp_path / 'master'
    path.write_text(f'id: test-master\ninclude: {pattern}\nloop_interval: 95\n')
    expected = salt.config.master_config(str(path), exit_on_config_errors=True)
    assert Sources().effective(path)['loop_interval'] == expected['loop_interval'] == 95


@pytest.mark.parametrize('bad', ['secret: [private-marker', 'include: master', 'loop_interval: no'])
def test_failure_never_exports_source(tmp_path, settings, caplog, bad):
    path = tmp_path / 'master'
    path.write_text(bad)
    result = collect_configuration('test', {'conf_file': str(path)})
    assert result.error and result.configuration is None
    assert 'private-marker' not in result.model_dump_json() + caplog.text
    assert path.read_text() == bad


def test_broken_schedule_is_not_renamed(tmp_path: Path, settings):
    folder = tmp_path / 'master.d'
    path = folder / '_schedule.conf'
    path.write_text('invalid: [')
    result = collect_configuration('test', {'conf_file': str(tmp_path / 'master')})
    assert result.error == 'read_failed'
    assert path.is_file()


def test_defaults_and_zero_are_distinct(settings):
    values = select_values({'keep_jobs_seconds': 0}, settings.SETTINGS)
    assert values.salt['keep_jobs_seconds'] == 0
    assert 'job_cache' not in values.salt


def test_catalog_is_derived_from_master_defaults(settings, monkeypatch):
    from saltbox_bridge.additional_options import option_catalog

    monkeypatch.setattr(
        salt.config,
        'DEFAULT_MASTER_OPTS',
        {
            'new_feature': True,
            'new_option': 'host-value',
            'secret': 'private-marker',
            'id': 'private-marker',
            'auto_accept': False,
            'netapi_enable_clients': [],
            'external_auth': {},
            'include': [],
        },
    )
    catalog = option_catalog()
    assert set(catalog) == {'new_feature', 'new_option'}
    assert catalog['new_feature'].kinds == ['boolean']
    assert catalog['new_feature'].default_json == 'true'
    assert catalog['new_option'].default_json is None
    assert option_catalog() is catalog


def test_additional_override_save_load_and_remove(tmp_path, monkeypatch, settings):
    from time import time
    from uuid import uuid4

    from saltbox_bridge_messages import ConfigurationValues, CoreConfigurationCommandRequest, fingerprint

    from saltbox_bridge import configuration_control, managed
    from saltbox_bridge.additional_options import startup_options

    generation = 1
    monkeypatch.setattr(managed, 'instance', lambda pidfile: [1, generation])
    root = tmp_path / 'state'
    main = tmp_path / 'master'
    main.write_text('id: test-master\nstate_output_diff: false\n')
    includes = tmp_path / 'master.d'
    root.mkdir()
    monkeypatch.setattr(managed, 'SALT_FILE', includes / 'zzz.conf')
    monkeypatch.setattr(managed, 'ROOT', root)
    opts = salt.config.master_config(str(main), exit_on_config_errors=True)

    def send(changes, expected=None):
        command = CoreConfigurationCommandRequest(
            master='test',
            operation_id=uuid4(),
            nonce=uuid4(),
            issued=int(time()),
            action='save',
            expected=expected or fingerprint(snapshot(opts, Sources())),
            changes=ConfigurationValues(salt={}, bridge={}, custom=changes),
        )
        return configuration_control.handle(command, 'test', opts).result

    data = {'state_output_diff': 'true', 'test_extension': '{"a":[1,"two",false]}', 'test_unset': 'null'}
    original = snapshot(opts, Sources())
    assert original.source_revision
    external = includes / 'local.conf'
    external.write_text('state_output_diff: true\nsecret: private-marker\n')
    updated = snapshot(opts, Sources())
    assert updated.saved == original.saved
    assert updated.source_revision != original.source_revision
    assert 'private-marker' not in updated.model_dump_json()
    assert send({'state_output_diff': 'false'}, fingerprint(original)) == 'conflict'
    assert not managed.overrides(managed.SALT_FILE)
    external.write_text('state_output_diff: false\n')
    assert send(data) == 'saved'
    pending = snapshot(opts, Sources())
    assert pending.saved.custom == data and pending.running.custom == {}
    startup_options.cache_clear()
    # The Bridge engine can restart while Salt Master is still using the old settings.
    assert snapshot(opts, Sources()).running.custom == {}
    generation += 1
    startup_options.cache_clear()
    opts = salt.config.master_config(str(main), exit_on_config_errors=True)
    assert snapshot(opts, Sources()).running.custom == data
    assert send({'test_unset': None}) == 'saved'
    assert 'test_unset' not in managed.overrides(managed.SALT_FILE)
    assert send({'state_output_diff': None, 'test_extension': None}) == 'saved'
    assert snapshot(opts, Sources()).running.custom == data
    # A rejected command must preserve the overrides active before the deletion.
    expected = fingerprint(snapshot(opts, Sources()))
    with monkeypatch.context() as patch:

        def invalid_snapshot(*args):
            raise ValueError

        patch.setattr(configuration_control, 'snapshot', invalid_snapshot)
        assert send({'other_option': 'true'}, expected) == 'invalid'
    startup_options.cache_clear()
    # A pending deletion must survive an engine restart as well.
    assert snapshot(opts, Sources()).running.custom == data
    generation += 1
    startup_options.cache_clear()
    opts = salt.config.master_config(str(main), exit_on_config_errors=True)
    assert opts['state_output_diff'] is False
    assert 'test_extension' not in opts
    assert not snapshot(opts, Sources()).running.custom


def test_additional_external_value_is_never_exported():
    from saltbox_bridge.additional_options import tracked_values

    with pytest.raises(ValueError) as error:
        tracked_values({'test_option': True}, {'test_option': 'private-marker'})
    assert 'private-marker' not in str(error.value)


@pytest.mark.parametrize('expire', [None, 0, 100_000_000_000])
def test_job_cleanup_handles_supported_expiration(settings, monkeypatch, expire):
    from unittest.mock import Mock

    from runners import saltbox_delator

    settings.SETTINGS.expire = expire
    redis = Mock()
    redis.zremrangebyscore.return_value = 1
    monkeypatch.setattr(saltbox_delator, 'get_sync_redis_client', lambda: redis)
    deleted = saltbox_delator.cleanup_expired_jobs()
    if expire is None:
        assert deleted == 0
        redis.zremrangebyscore.assert_not_called()
    else:
        assert deleted == 1
        assert (redis.zremrangebyscore.call_args.kwargs['max'] < 0) == bool(expire)
