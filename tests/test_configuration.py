from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import salt.config
from saltbox_bridge_messages.configuration import BridgeConfigurationResponse

from saltbox_bridge.configuration import collect_configuration, read_saved_salt, select_values


@pytest.fixture
def settings(monkeypatch):
    def load():
        return SimpleNamespace(**{'redis_password': 'private-marker', 'expire': None, 'sshfs_sync_on': False})

    config = SimpleNamespace(SETTINGS=load(), load_settings=load, BRIDGE_LOG_LEVEL='INFO')
    monkeypatch.setitem(sys.modules, 'saltbox_bridge.config', config)
    return config


def test_read_only_snapshot(tmp_path, settings):
    path = tmp_path / 'master'
    path.write_text('presence_events: true\nloop_interval: 120\nsecret: private-marker\n')
    opts = {'conf_file': str(path), 'presence_events': False, 'loop_interval': 60, 'secret': 'private-marker'}
    reply = collect_configuration('test', opts)
    assert 'private-marker' not in reply.model_dump_json()
    assert BridgeConfigurationResponse.model_validate_json(reply.model_dump_json()) == reply
    assert reply.configuration
    assert reply.configuration.running.salt == {'loop_interval': 60, 'presence_events': False}
    assert reply.configuration.running.bridge == {'expire': None, 'sshfs_sync_on': False, 'log_level': 'INFO'}
    assert reply.configuration.saved.salt['loop_interval'] == 120
    assert 'log_level' not in reply.configuration.saved.bridge


def test_include_precedence_matches_salt(tmp_path, settings):
    path = tmp_path / 'master'
    path.write_text('id: test-master\ninclude: extra.conf\nworker_threads: 2\npeer: {test: []}\n')
    folder = tmp_path / 'master.d'
    folder.mkdir()
    (folder / 'a.conf').write_text('loop_interval: 120\n')
    (folder / 'b.conf').write_text('loop_interval: 80\n')
    (tmp_path / 'extra.conf').write_text('include: nested.conf\n')
    (tmp_path / 'nested.conf').write_text('loop_interval: 90.5\npresence_events: false\n')
    expected = salt.config.master_config(str(path), exit_on_config_errors=True)
    actual = select_values(read_saved_salt(path), settings.SETTINGS)
    assert actual == select_values(expected, settings.SETTINGS)
    assert actual.salt['loop_interval'] == pytest.approx(90.5)
    assert actual.salt['presence_events'] is False
    assert actual.salt['worker_threads'] == 3


@pytest.mark.parametrize('bad', ['secret: [private-marker', 'include: missing', 'include: master', 'loop_interval: no'])
def test_failure_never_exports_source(tmp_path, settings, caplog, bad):
    path = tmp_path / 'master'
    path.write_text(bad)
    result = collect_configuration('test', {'conf_file': str(path)})
    assert result.error and result.configuration is None
    assert 'private-marker' not in result.model_dump_json() + caplog.text
    assert path.read_text() == bad


def test_broken_schedule_is_not_renamed(tmp_path: Path, settings):
    folder = tmp_path / 'master.d'
    folder.mkdir()
    path = folder / '_schedule.conf'
    path.write_text('invalid: [')
    result = collect_configuration('test', {'conf_file': str(tmp_path / 'master')})
    assert result.error == 'read_failed'
    assert path.is_file()


def test_defaults_and_zero_are_distinct(settings):
    values = select_values({'keep_jobs_seconds': 0}, settings.SETTINGS)
    assert values.salt['keep_jobs_seconds'] == 0
    assert 'job_cache' not in values.salt
