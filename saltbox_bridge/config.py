from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import DirectoryPath, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict, YamlConfigSettingsSource

from saltbox_bridge.managed import bridge_options, locked
from saltbox_bridge.utils.ssh import ensure_ssh_key
from saltbox_bridge.utils.types import SslCertReqs

DEFAULT_LOG_LEVEL = os.getenv('SALTBOX_BRIDGE_LOG_LEVEL', 'INFO').upper()


def configure_logging(format: str) -> None:
    formatter = logging.Formatter(format)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root_logger = logging.getLogger()
    root_logger.propagate = False
    root_logger.setLevel(SETTINGS.log_level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)


logger = logging.getLogger(__name__)


@dataclass
class FaststreamRedisConf:
    url: str
    username: str
    password: str
    ssl_cert_reqs: SslCertReqs = 'required'
    ssl_ca_certs: str | None = None


class Settings(BaseSettings):
    # Redis
    redis_host: str = 'localhost'
    redis_port: int = 6379
    redis_username: str
    redis_password: str
    redis_db: int = 0
    redis_ssl_use: bool = True
    redis_ssl_cert_reqs: SslCertReqs = 'required'
    redis_ssl_ca_certs: str | None = None

    # General Salt.Box
    log_level: str = DEFAULT_LOG_LEVEL
    var_dir: DirectoryPath = Path('/var/lib/saltbox-bridge/')
    expire: int | None = 604800
    max_count_of_gather_minions: int = 100
    faststream_app_sleep_time: float = 0.001
    delator_wait_time: int = 5
    runner_wait_time: int = 5
    runner_batch_size: int = 100
    runner_max_retries_to_run_job: int = 10

    # SSH server to obtain Salt.Box SLS files and modules
    salt_conf_server: str
    salt_conf_port: int = 1022
    salt_conf_user: str = 'master'
    salt_conf_source: Path = Path('/srv/master/salt/')
    salt_conf_destination: Path = Path('/srv/saltbox_salt/')
    salt_conf_custom_sync_on: bool = True
    salt_conf_custom_source: Path = Path('/srv/master/salt_custom/')
    salt_conf_custom_destination: Path = Path('/srv/salt_custom/')

    # SSHFS replication
    sshfs_sync_on: bool = True
    sshfs_server: str | None = None
    sshfs_port: int = 1022
    sshfs_user: str = 'saltbox'
    sshfs_source: Path = Path('/srv/sshfs/')
    sshfs_destination: Path = Path('/srv/sshfs/')

    model_config = SettingsConfigDict(yaml_file='/etc/salt/saltbox')

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, YamlConfigSettingsSource(settings_cls))

    @model_validator(mode='after')
    def check_sshfs_server(self) -> Settings:
        if self.sshfs_sync_on and not self.sshfs_server:
            msg = 'sshfs_server is required when sshfs_sync_on is enabled'
            raise ValueError(msg)
        return self

    @property
    def ssh_dir(self) -> Path:
        return self.var_dir / 'ssh'

    def get_ssh_key_path(self, service: Literal['sshfs', 'salt_conf'], *, public: bool = False) -> Path:
        key = self.ssh_dir / f'{service}_ed25519'
        return key.with_suffix('.pub') if public else key

    def sync_pillar(self) -> dict[str, Any]:
        """Share the same installation settings between the read-only probe and Salt state."""
        return {
            'ssh_dir': str(self.ssh_dir),
            'sshfs_sync_on': self.sshfs_sync_on,
            'sshfs_server': self.sshfs_server,
            'sshfs_port': self.sshfs_port,
            'sshfs_user': self.sshfs_user,
            'sshfs_privkey': str(self.get_ssh_key_path('sshfs')),
            'sshfs_pubkey': str(self.get_ssh_key_path('sshfs', public=True)),
            'sshfs_source': f'{self.sshfs_source}/',
            'sshfs_destination': f'{self.sshfs_destination}/',
            'salt_conf_server': self.salt_conf_server,
            'salt_conf_port': self.salt_conf_port,
            'salt_conf_user': self.salt_conf_user,
            'salt_conf_privkey': str(self.get_ssh_key_path('salt_conf')),
            'salt_conf_pubkey': str(self.get_ssh_key_path('salt_conf', public=True)),
            'salt_conf_source': f'{self.salt_conf_source}/',
            'salt_conf_destination': f'{self.salt_conf_destination}/',
            'salt_conf_custom_sync_on': self.salt_conf_custom_sync_on,
            'salt_conf_custom_source': f'{self.salt_conf_custom_source}/',
            'salt_conf_custom_destination': f'{self.salt_conf_custom_destination}/',
        }

    @property
    def redis_protocol(self) -> str:
        return 'rediss' if self.redis_ssl_use else 'redis'

    @property
    def faststream_redis_conf(self) -> FaststreamRedisConf:
        return FaststreamRedisConf(
            url=f'{self.redis_protocol}://{self.redis_host}:{self.redis_port}',
            username=self.redis_username,
            password=self.redis_password,
            ssl_cert_reqs=self.redis_ssl_cert_reqs,
            ssl_ca_certs=self.redis_ssl_ca_certs,
        )


SETTINGS: Settings


def initialize(opts: dict, *, engine: bool = False) -> None:
    """Load the active configuration once Salt has populated the extension's __opts__."""
    global SETTINGS
    SETTINGS = Settings(**bridge_options(opts))
    if engine:
        # Agent, Delator and Job Runner authenticate independently with the same keys.
        with locked(SETTINGS.var_dir):
            for directory in (SETTINGS.var_dir / 'gpg', SETTINGS.ssh_dir):
                if not directory.exists():
                    logger.info('Creating directory for keys: %s', directory)
                    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                directory.chmod(0o700)
            ensure_ssh_key(SETTINGS.get_ssh_key_path('salt_conf'))
            ensure_ssh_key(SETTINGS.get_ssh_key_path('sshfs'))
