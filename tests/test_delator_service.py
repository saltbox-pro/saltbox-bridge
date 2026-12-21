import asyncio
import json
from unittest.mock import AsyncMock

import pytest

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


@pytest.mark.parametrize('buffered', [False, True], ids=['live', 'buffered'])
def test_unserializable_event_does_not_interrupt_delivery(buffered, caplog):
    bridge = object.__new__(SaltBridge)
    bridge.master_id = 'a'
    bridge.redis_client = AsyncMock()
    invalid = {'tag': 'salt/job/1/ret/m', 'data': {'return': b'private-marker'}}
    valid = {'tag': 'salt/job/2/ret/m', 'data': {'return': True}}
    presence = {'tag': 'salt/presence/present', 'data': {'present': ['m']}}
    bridge.local_buffer = [invalid, valid] if buffered else []

    async def deliver():
        if not buffered:
            await bridge.process(invalid)
            await bridge.process(valid)
        await bridge.process(presence)

    asyncio.run(deliver())
    assert not bridge.local_buffer
    assert [json.loads(call.args[1]) for call in bridge.redis_client.rpush.await_args_list] == [
        {'master_id': 'a', **valid},
        {'master_id': 'a', **presence},
    ]
    errors = [record.message for record in caplog.records if record.levelname == 'ERROR']
    assert len(errors) == 1
    assert invalid['tag'] in errors[0]
    assert 'private-marker' not in caplog.text
