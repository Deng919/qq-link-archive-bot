import asyncio
import json
import time

import httpx
import pytest


def event(owner='alice', mid='m1', content='收藏 https://example.com/a'):
    return {'op': 0, 's': 2, 't': 'C2C_MESSAGE_CREATE', 'id': 'EVENT-ID', 'd': {'id': mid, 'author': {'user_openid': owner}, 'content': content, 'timestamp': '2026-11-04T10:00:00+08:00'}}


def make_bot(tmp_path, allowed=('alice',), **kwargs):
    from qq_link_archive import Store, ArchiveService
    from qq_link_archive.bot import Bot
    store = Store(tmp_path / 'bot.sqlite')
    sent = []
    class QQ:
        async def reply(self, owner, content, msg_id, msg_seq=1):
            sent.append((owner, content, msg_id, msg_seq))
    bot = Bot(ArchiveService(store), QQ(), allowed=allowed, **kwargs)
    return bot, store, sent


def test_real_event_is_saved_before_enrichment_and_reply_has_original_context(tmp_path):
    bot, store, sent = make_bot(tmp_path)
    payload = event()
    payload['d'].pop('timestamp')  # new event in test clock
    assert bot.enqueue(payload)
    asyncio.run(bot.process_one())
    assert len(store.list('alice')) == 1
    assert sent[0][0] == 'alice' and sent[0][2:] == ('m1', 1)
    assert '已保存' in sent[0][1]
    assert 'https://' not in sent[0][1]
    assert bot.enqueue(payload) is False
    assert asyncio.run(bot.process_one()) is False
    assert len(sent) == 1


def test_unauthorized_event_does_not_fetch_save_or_reply(tmp_path):
    bot, store, sent = make_bot(tmp_path)
    assert bot.enqueue(event(owner='mallory')) is False
    assert store.list() == [] and sent == []


def test_pairing_is_expiring_one_use_and_persists_allowed_user(tmp_path):
    from qq_link_archive.bot import Pairing
    pairing = Pairing('a-long-private-code', ttl=60)
    bot, store, sent = make_bot(tmp_path, allowed=(), pairing=pairing)
    p = event(content='绑定 a-long-private-code')
    p['d'].pop('timestamp')
    assert bot.enqueue(p)
    asyncio.run(bot.process_one())
    assert store.is_allowed('alice')
    assert not bot.enqueue(event(owner='bob', content='绑定 a-long-private-code'))
    new_bot, _, _ = make_bot(tmp_path, allowed=())
    assert new_bot.enqueue(event(mid='m2'))
    assert Pairing('expired', ttl=-1).consume('expired') is False


def test_reply_failure_retains_archive_and_recovers_same_sequence(tmp_path):
    bot, store, sent = make_bot(tmp_path)
    class BrokenQQ:
        async def reply(self, *args, **kwargs):
            raise RuntimeError('network failure')
    bot.qq = BrokenQQ()
    p = event()
    p['d'].pop('timestamp')
    bot.enqueue(p)
    asyncio.run(bot.process_one())
    assert len(store.list('alice')) == 1
    # A deliberate restart retries durable outbox replies while still valid.
    restarted, _, recovered = make_bot(tmp_path)
    asyncio.run(restarted.process_one())
    assert len(recovered) == 1 and recovered[0][2:] == ('m1', 1)
    assert len(store.list('alice')) == 1


def test_queries_do_not_leak_other_users_or_repeat_urls(tmp_path):
    bot, store, sent = make_bot(tmp_path)
    from qq_link_archive import ArchiveService
    private = ArchiveService(store).ingest('bob', 'b1', '秘密 https://example.org/private').items[0]
    bot.enqueue(event(mid='query', content=f'查看 {private["id"]}'))
    # Replace historical test timestamp so passive reply remains valid.
    with store.connect() as db:
        db.execute('UPDATE inbox SET received_at=?', (time.time(),))
    asyncio.run(bot.process_one())
    assert '没有找到' in sent[0][1]


def test_expired_message_is_archived_without_attempting_active_reply(tmp_path):
    bot, store, sent = make_bot(tmp_path)
    p = event()
    p['d']['timestamp'] = '2020-01-01T00:00:00+00:00'
    bot.enqueue(p)
    asyncio.run(bot.process_one())
    assert len(store.list('alice')) == 1
    assert sent == []


def test_token_refresh_and_reply_retries_use_same_msg_seq():
    from qq_link_archive.qq import QQClient
    calls = []
    def handler(request):
        calls.append((str(request.url), json.loads(request.content) if request.content else None))
        if request.url.path.endswith('getAppAccessToken'):
            assert calls[-1][1] == {'appId': 'app', 'clientSecret': 'secret'}
            return httpx.Response(200, json={'access_token': 'token', 'expires_in': '7200'})
        sends = [c for c in calls if c[0].endswith('/messages')]
        return httpx.Response(503 if len(sends) == 1 else 200, json={'code': 500} if len(sends) == 1 else {'id': 'sent'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            qq = QQClient('app', 'secret', client=client, retry_delay=0)
            await qq.reply('alice', '已保存', 'received-id', 1)
            await qq.token()
            qq.expires_at = 0
            await qq.token()
    asyncio.run(run())
    sends = [c[1] for c in calls if c[0].endswith('/messages')]
    assert sends == [{'content': '已保存', 'msg_type': 0, 'msg_id': 'received-id', 'msg_seq': 1}] * 2
    assert len([c for c in calls if c[0].endswith('getAppAccessToken')]) == 2


def test_api_errors_never_expose_secrets_or_response_bodies():
    from qq_link_archive.qq import QQClient, QQError
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={'message': 'secret-token-private-details'}))) as client:
            with pytest.raises(QQError) as error:
                await QQClient('app', 'secret', client=client).token()
            assert 'secret' not in str(error.value)
    asyncio.run(run())


def test_gateway_identify_resume_and_durable_sequence(tmp_path):
    from qq_link_archive.qq import Gateway
    bot, store, sent = make_bot(tmp_path)
    class QQ:
        async def token(self):
            return 'token'
    class WS:
        def __init__(self):
            self.sent = []
        async def send(self, raw):
            self.sent.append(json.loads(raw))
    async def run():
        gateway = Gateway(QQ(), bot)
        ws = WS()
        await gateway.dispatch(ws, {'op': 10, 'd': {'heartbeat_interval': 45000}})
        assert ws.sent[0]['op'] == 2
        assert ws.sent[0]['d']['intents'] == 1 << 25
        await gateway.dispatch(ws, {'op': 0, 's': 1, 't': 'READY', 'd': {'session_id': 'sid'}})
        await gateway.dispatch(ws, event())
        assert gateway.sequence == 2
        await gateway.dispatch(ws, {'op': 10, 'd': {'heartbeat_interval': 45000}})
        assert ws.sent[-1]['op'] == 6
        assert ws.sent[-1]['d']['seq'] == 2
        await gateway.dispatch(ws, {'op': 11})
        assert gateway.acknowledged
        with pytest.raises(ConnectionError):
            await gateway.dispatch(ws, {'op': 9, 'd': False})
        assert gateway.session_id is None
    asyncio.run(run())


def test_missing_heartbeat_ack_closes_connection(tmp_path):
    from qq_link_archive.qq import Gateway
    bot, _, _ = make_bot(tmp_path)
    class WS:
        def __init__(self):
            self.sent = []
            self.closed = False
        async def send(self, raw):
            self.sent.append(json.loads(raw))
        async def close(self, **kwargs):
            self.closed = True
    async def run():
        gateway = Gateway(None, bot)
        ws = WS()
        await asyncio.wait_for(gateway.heartbeat(ws, 0.001), 1)
        assert ws.closed and ws.sent[0]['op'] == 1
    asyncio.run(run())
