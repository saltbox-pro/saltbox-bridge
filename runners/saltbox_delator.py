"""
FastMS engines.saltbox_delator related functions
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from redis import ConnectionError
from salt.exceptions import CommandExecutionError  # type: ignore

from saltbox_bridge import config
from saltbox_bridge.redis import get_sync_redis_client

__opts__: dict = {}

LOGGER = logging.getLogger(__name__)


def __virtual__() -> bool:  # ruff: ignore[dunder-function-name]
    config.initialize(__opts__)
    return True


def cleanup_expired_jobs() -> int:
    """
    Cleanup expired records in jobs sorted set and return amount of deletions
    """
    if config.SETTINGS.expire is None:
        LOGGER.info('Expiration is disabled with expire option, nothing to do')
        return 0

    redis_client = get_sync_redis_client()
    expiration_time = (datetime.now(tz=timezone.utc) - timedelta(seconds=config.SETTINGS.expire)).timestamp()
    try:
        LOGGER.info('Running expired job records cleanup')
        deleted_jobs_num = redis_client.zremrangebyscore('jobs', min=0.0, max=expiration_time)
        LOGGER.info('%i expired job records deleted', deleted_jobs_num)
        return deleted_jobs_num
    except ConnectionError as err:
        raise CommandExecutionError(err) from err
