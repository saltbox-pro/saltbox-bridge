from __future__ import annotations

from typing import Any

import redis
from redis import asyncio as aioredis

from saltbox_bridge import config


def _options() -> dict[str, Any]:
    return {
        'host': config.SETTINGS.redis_host,
        'port': config.SETTINGS.redis_port,
        'db': config.SETTINGS.redis_db,
        'username': config.SETTINGS.redis_username,
        'password': config.SETTINGS.redis_password,
        'ssl': config.SETTINGS.redis_ssl_use,
        'ssl_cert_reqs': config.SETTINGS.redis_ssl_cert_reqs,
        'ssl_ca_certs': config.SETTINGS.redis_ssl_ca_certs,
    }


def get_sync_redis_client() -> redis.Redis:
    return redis.Redis(**_options())


def get_redis_client() -> aioredis.Redis:
    return aioredis.Redis(**_options())
