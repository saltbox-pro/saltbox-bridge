import asyncio
import json
from unittest.mock import AsyncMock

from saltbox_bridge.delator_service import SaltBridge


def test_reconnect_skips_presence_and_keeps_job_returns():
    bridge = object.__new__(SaltBridge)
    bridge.local_buffer = [
        {'tag': tag, 'data': {}} for tag in ['salt/presence/present', 'salt/presence/change', 'salt/job/1/ret/m']
    ]
    bridge.master_id = 'a'
    bridge.redis_client = AsyncMock()
    asyncio.run(bridge.process({'tag': 'salt/job/2/ret/m', 'data': {}}))
    assert not bridge.local_buffer
    calls = bridge.redis_client.rpush.await_args_list
    assert [(call.args[0], json.loads(call.args[1])) for call in calls] == [
        ('salt-events:a:to_process', {'master_id': 'a', 'tag': tag, 'data': {}})
        for tag in ['salt/job/1/ret/m', 'salt/job/2/ret/m']
    ]
    asyncio.run(bridge.process({'tag': 'salt/presence/change', 'data': {}}))
    assert bridge.redis_client.rpush.await_count == 2
