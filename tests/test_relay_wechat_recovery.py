"""Synthetic recovery regressions; HTTP uses MockTransport exclusively."""
import asyncio
import json
import sqlite3
import threading

import httpx
import pytest

from qq_relay.config import Settings
from qq_relay.preferences import load_preferences, save_preferences
from qq_relay.service import Relay
from qq_relay.wechat import HttpWeChatProvider


async def eventually(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(.005)


async def cancel(*tasks):
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize('source', ['source-a', 'source-b'])
def test_restarted_queued_waits_for_persisted_source_validation(tmp_path, source):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        posts = []

        async def handler(request):
            if request.url.path == '/v1/status':
                entered.set()
                await release.wait()
                return httpx.Response(200, json={'stream_id': source, 'online': True})
            if request.url.path == '/v1/events':
                return httpx.Response(200, json={'events': [], 'next_cursor': 0})
            posts.append((request.headers['Idempotency-Key'], json.loads(request.content)))
            return httpx.Response(202, json={'request_id': 'b' * 32, 'state': 'sent'})

        settings = Settings(tmp_path, wechat_allowed=('peer',))
        first = Relay(settings, None, wechat=object())
        first.store.ingest_channel_batch('wechat', 'source-a', [], 0)
        body = {'type': 'text', 'mode': 'proactive', 'platform': 'wechat',
                'target': 'peer', 'content': 'synthetic queued reply'}
        queued = first.send(body, 'original-client-key')
        async with httpx.AsyncClient(base_url='http://127.0.0.1', transport=httpx.MockTransport(handler)) as client:
            provider = HttpWeChatProvider('http://127.0.0.1', 'k' * 24, client=client)
            relay = Relay(settings, None, wechat=provider)
            relay.store.recover()
            pump = asyncio.create_task(relay.wechat_pump())
            await entered.wait()
            sender = asyncio.create_task(relay.sender('wechat'))
            try:
                await asyncio.sleep(.05)
                assert relay.store.message(queued['request_id'])['state'] == 'queued'
                assert not posts
                release.set()
                if source == 'source-a':
                    await eventually(lambda: relay.store.message(queued['request_id'])['state'] == 'sent')
                    assert posts == [(queued['request_id'], dict(body, stream_id='source-a'))]
                    assert relay.send(body, 'original-client-key')['request_id'] == queued['request_id']
                else:
                    await eventually(lambda: relay.wechat_error == 'channel_stream_changed')
                    await asyncio.sleep(.1)
                    assert relay.store.message(queued['request_id'])['state'] == 'queued'
                    assert not posts
                assert not sender.done()
            finally:
                await cancel(pump, sender)
    asyncio.run(run())


def test_http_provider_observed_stream_alone_cannot_authorize_sender(tmp_path):
    async def run():
        posts = []
        def handler(request):
            posts.append(request)
            return httpx.Response(202, json={'request_id': 'b' * 32, 'state': 'sent'})
        async with httpx.AsyncClient(base_url='http://127.0.0.1', transport=httpx.MockTransport(handler)) as client:
            provider = HttpWeChatProvider('http://127.0.0.1', 'k' * 24, client=client)
            # Even a provider reporting a completed poll must match the durable source.
            provider.stream_id = 'source-b'
            provider.ready = True
            relay = Relay(Settings(tmp_path, wechat_allowed=('peer',)), None, wechat=provider)
            relay.store.ingest_channel_batch('wechat', 'source-a', [], 0)
            row = relay.send({'type': 'text', 'mode': 'proactive', 'platform': 'wechat',
                              'target': 'peer', 'content': 'synthetic'}, 'old-key')
            task = asyncio.create_task(relay.sender('wechat'))
            try:
                await asyncio.sleep(.1)
                assert relay.store.message(row['request_id'])['state'] == 'queued'
                assert not posts
            finally:
                await cancel(task)
    asyncio.run(run())


def test_local_native_provider_without_http_stream_can_send(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from qq_relay.wechat_native.server import AsyncNative

    class Backend:
        def send_text(self, target, content, **kwargs):
            return {'verified': target == 'peer' and content == 'synthetic'}

    async def run():
        with ThreadPoolExecutor(max_workers=1) as pool:
            native = AsyncNative(pool, Backend())
            relay = Relay(Settings(tmp_path, wechat_allowed=('peer',)), None, wechat=native)
            row = relay.send({'type': 'text', 'mode': 'proactive', 'platform': 'wechat',
                              'target': 'peer', 'content': 'synthetic'}, 'native-key')
            task = asyncio.create_task(relay.sender('wechat'))
            try:
                await eventually(lambda: relay.store.message(row['request_id'])['state'] == 'sent')
                assert relay.store.message(row['request_id'])['result'] == {'verified': True}
            finally:
                await cancel(task)
    asyncio.run(run())


def test_unready_http_wechat_does_not_block_qq_mixed_sender(tmp_path):
    async def run():
        posts = []
        def handler(request):
            posts.append(request)
            return httpx.Response(500, json={})
        class QQ:
            async def send(self, target, payload):
                return {'id': 'qq-result'}
        async with httpx.AsyncClient(base_url='http://127.0.0.1', transport=httpx.MockTransport(handler)) as client:
            provider = HttpWeChatProvider('http://127.0.0.1', 'k' * 24, client=client)
            provider.stream_id = 'source-a'
            relay = Relay(Settings(tmp_path, allowed=('peer',), wechat_allowed=('peer',)), QQ(), wechat=provider)
            relay.store.ingest_channel_batch('wechat', 'source-a', [], 0)
            wx = relay.send({'type': 'text', 'mode': 'proactive', 'platform': 'wechat',
                             'target': 'peer', 'content': 'synthetic wx'}, 'wx-key')
            qq = relay.send({'type': 'text', 'mode': 'proactive', 'target': 'peer',
                             'content': 'synthetic qq'}, 'qq-key')
            task = asyncio.create_task(relay.sender())
            try:
                await eventually(lambda: relay.store.message(qq['request_id'])['state'] == 'sent')
                assert relay.store.message(wx['request_id'])['state'] == 'queued'
                assert not posts
            finally:
                await cancel(task)
    asyncio.run(run())


def test_busy_claim_retries_without_blocking_event_loop(tmp_path):
    async def run():
        relay = Relay(Settings(tmp_path, allowed=('peer',)), None)
        entered, release = threading.Event(), threading.Event()
        errors = []
        def lock_database():
            try:
                with sqlite3.connect(relay.store.path) as db:
                    db.execute('BEGIN IMMEDIATE')
                    entered.set()
                    assert release.wait(6)
            except BaseException as exc:
                errors.append(exc)
        thread = threading.Thread(target=lock_database)
        thread.start()
        await asyncio.to_thread(entered.wait, 2)
        sender = asyncio.create_task(relay.sender('qq'))
        try:
            # This callback must execute while the competing connection still owns the lock.
            start = asyncio.get_running_loop().time()
            await asyncio.sleep(.05)
            assert asyncio.get_running_loop().time() - start < .5
            await asyncio.sleep(2.1)
            assert not sender.done()
            release.set()
            await asyncio.to_thread(thread.join, 2)
            class QQ:
                async def send(self, target, payload):
                    return {'id': 'synthetic-qq-result'}
            relay.qq = QQ()
            row = relay.send({'type': 'text', 'mode': 'proactive', 'target': 'peer',
                              'content': 'synthetic'}, 'qq-key')
            await eventually(lambda: relay.store.message(row['request_id'])['state'] == 'sent')
        finally:
            release.set()
            await asyncio.to_thread(thread.join, 2)
            await cancel(sender)
        assert not errors

    asyncio.run(run())


def test_session_only_wechat_preferences_roundtrip_and_require_key_at_start(tmp_path):
    path = tmp_path / 'settings.json'
    settings = Settings(tmp_path, app_id='synthetic-app', allowed=('qq-peer',),
                        wechat_url='http://127.0.0.1:17861', wechat_key='k' * 24,
                        wechat_allowed=('peer',))
    save_preferences(path, settings, remember=False)
    restored, remember = load_preferences(path)
    assert not remember and not restored.wechat_key
    assert restored.wechat_url == 'http://127.0.0.1:17861'
    assert restored.app_id == 'synthetic-app' and restored.allowed == ('qq-peer',)
    assert 'k' * 24 not in path.read_text()
    with pytest.raises(ValueError):
        restored.validate(qq=False)
    save_preferences(path, restored, remember=False)
    assert load_preferences(path)[0].wechat_url == restored.wechat_url


def test_remembered_wechat_preferences_restore_key(tmp_path):
    settings = Settings(tmp_path, wechat_url='http://127.0.0.1:17861', wechat_key='k' * 24)
    path = tmp_path / 'settings.json'
    save_preferences(path, settings, remember=True)
    restored, remember = load_preferences(path)
    assert remember and restored == settings
    assert 'k' * 24 not in path.read_text()
