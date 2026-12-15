from __future__ import annotations

import pytest
import salt._logging

from saltbox_bridge import config, managed
from saltbox_bridge.additional_options import option_catalog, startup_options


def pytest_configure() -> None:
    # Pytest captures the logs. Salt must not flush them to a closed stream at exit.
    salt._logging.shutdown_temp_handler()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    folder = tmp_path / 'master.d'
    folder.mkdir()
    base = tmp_path / 'saltbox'
    base.write_text(
        f'var_dir: {tmp_path}\nredis_username: user\nredis_password: private-marker\n'
        'salt_conf_server: example.invalid\nsshfs_server: example.invalid\nsshfs_sync_on: false\n'
        'salt_conf_custom_sync_on: false\nexpire: null\n'
    )
    monkeypatch.setitem(config.Settings.model_config, 'yaml_file', str(base))
    monkeypatch.setattr(managed, 'BASE_FILE', base)
    monkeypatch.setattr(managed, 'SALT_FILE', folder / 'zzz-saltbox-managed.conf')
    monkeypatch.setattr(managed, 'ROOT', tmp_path / 'state')
    monkeypatch.setattr(config, 'SETTINGS', config.Settings(), raising=False)
    startup_options.cache_clear()
    option_catalog.cache_clear()
    yield config
    startup_options.cache_clear()
    option_catalog.cache_clear()
