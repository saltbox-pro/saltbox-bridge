from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

from faststream import BaseMiddleware, Context
from faststream.broker.message import StreamMessage
from faststream.redis.message import RedisMessage
from faststream.types import AsyncFuncAny
from faststream.utils.context.repository import context
from saltbox_bridge_messages import BridgeMessageBase

from saltbox_bridge.configuration_control import RestartReceipt, restart_master

LOGGER = logging.getLogger(__name__)
Message = Annotated[RedisMessage, Context()]


class MastersAuthMiddleware(BaseMiddleware):
    async def consume_scope(self, call_next: AsyncFuncAny, msg: StreamMessage[Any]) -> Any:
        try:
            message = BridgeMessageBase(**await msg.decode())  # type: ignore[arg-type]
        except Exception as e:
            error = f'Failed to decode message:\n{msg}\n{e}'
            LOGGER.error(error)
            return None

        salt_master: str = context.get('salt_master')

        if message.master and message.master != salt_master:
            LOGGER.error('Unknown master "%s"', message.master)
            return None

        return await super().consume_scope(call_next, msg)


class RestartAfterReply(BaseMiddleware):
    async def publish_scope(self, call_next: AsyncFuncAny, msg: Any, *args: Any, **kwargs: Any) -> Any:
        if not isinstance(msg, RestartReceipt):
            return await call_next(msg, *args, **kwargs)
        published = False
        try:
            result = await call_next(msg, *args, **kwargs)
            published = True
            return result
        finally:
            await asyncio.to_thread(restart_master, msg.operation_id.hex, published=published)
