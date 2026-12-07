from __future__ import annotations

import logging
from typing import Any

# Salt context
__opts__: dict[str, Any] = {}

logger = logging.getLogger(__name__)


def get_saltbox_master_id(opts: dict[str, Any] | None = None) -> str:
    if opts is None:
        opts = __opts__
    name = 'saltbox_master_id'
    old_name = 'salt_box_master_id'

    if old_name in opts:
        logger.warning(
            'Deprecated option name "%s"! Use "%s".',
            old_name, name,
        )
    value = opts.get(name)
    if value is None:
        value = opts.get(old_name)
    if value is None:
        msg = f'Missing Master config {name} value'
        raise ValueError(msg)
    if not isinstance(value, str):
        msg = f'Master config {name} value is not a str'
        raise ValueError(msg)
    return value
