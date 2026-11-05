import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import httpx


class FakeQQ:
    def __init__(self): self.sent = []; self.uploads = []
    async def send(self, target, payload):
        self.sent.append((target, payload))
        return {'id': 'sent-' + str(len(self.sent))}
    async def upload(self, target, path, name, mime):
        self.uploads.append((name, path.read_bytes()))
        return {'file_info': 'media-1', 'ttl': 300}


@asynccontextmanager
async def server(tmp_path, **overrides):
    from aiohttp import web
    from qq_relay.api import create_app
    from qq_relay.service import Relay
    from qq_relay.config import Settings
    settings = replace(Settings(tmp_path, 'app', 'secret', api_key='test-key-12345678901234567890', allowed=('alice',)), **overrides)
    qq = FakeQQ()
    relay = Relay(settings, qq)
    relay.enable_pairing()
    runner = web.AppRunner(create_app(relay), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    sender = asyncio.create_task(relay.sender())
    async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}', headers={'Authorization': 'Bearer '+settings.api_key}) as client:
        try: yield relay, qq, client
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
            await runner.cleanup()


def message(mid='m1', content=' hello. https://example.org\n', **extra):
    return {'op': 0, 's': 2, 't': 'C2C_MESSAGE_CREATE', 'd': {
        'id': mid, 'author': {'user_openid': 'alice'}, 'content': content, **extra}}


async def completed(client, request_id):
    for _ in range(100):
        row = (await client.get('/v1/messages/' + request_id)).json()
        if row['state'] != 'queued' and row['state'] != 'sending': return row
        await asyncio.sleep(.01)
    raise AssertionError('send did not finish')


def test_real_http_auth_long_poll_fidelity_and_independent_cursor(tmp_path):
    async def run():
        async with server(tmp_path) as (relay, qq, client):
            denied = await client.get('/v1/status', headers={'Authorization': ''})
            assert denied.status_code == 401
            assert (await client.get('/v1/status', headers={'Origin': 'https://example.org'})).status_code == 403
            poll = asyncio.create_task(client.get('/v1/events?after=0&wait=2'))
            await asyncio.sleep(.05)
            event = message(ark_data={'fields': {'title': 'card'}}, msg_elements=[{'content': 'quote'}])
            relay.enqueue(event, 'session', 2)
            result = (await poll).json()
            assert result['events'][0]['raw'] == event
            assert result['events'][0]['content'] == ' hello. https://example.org\n'
            assert (await client.get('/v1/events?after=0')).json() == result
            assert (await client.get('/v1/events?after=1')).json()['events'] == []
            assert qq.sent == []  # inbound chat must not generate a business reply
    asyncio.run(run())


def test_external_text_requests_receipts_idempotency_and_sequences(tmp_path):
    async def run():
        async with server(tmp_path) as (relay, qq, client):
            relay.enqueue(message(), 'sid', 2)
            body = {'type': 'text', 'reply_to': 1, 'content': '  v1.2 https://example.org\n'}
            r = await client.post('/v1/messages', json=body, headers={'Idempotency-Key': 'one'})
            assert r.status_code == 202, r.text
            row = await completed(client, r.json()['request_id'])
            assert row['state'] == 'sent' and row['result']['id'] == 'sent-1'
            same = await client.post('/v1/messages', json=body, headers={'Idempotency-Key': 'one'})
            assert same.json()['request_id'] == row['request_id']
            assert (await client.post('/v1/messages', json={**body, 'content': 'different'}, headers={'Idempotency-Key': 'one'})).status_code == 409
            second = await client.post('/v1/messages', json={**body, 'content': 'second'}, headers={'Idempotency-Key': 'two'})
            await completed(client, second.json()['request_id'])
            assert qq.sent[0][1]['content'] == '  v1.2 https://example.org\n'
            assert [p['msg_seq'] for _, p in qq.sent] == [1, 2]
            assert (await client.post('/v1/messages', json={'type': 'text', 'mode': 'proactive', 'target': 'stranger', 'content': 'x'}, headers={'Idempotency-Key': 'no'})).status_code == 403
    asyncio.run(run())


def test_file_upload_download_and_send_exact_bytes(tmp_path):
    async def run():
        async with server(tmp_path, file_limit=16, file_quota=32) as (relay, qq, client):
            relay.enqueue(message(), 'sid', 2)
            uploaded = await client.post('/v1/files', files={'file': ('../report.bin', b'abc\x00def', 'application/octet-stream')})
            assert uploaded.status_code == 201, uploaded.text
            fid = uploaded.json()['file_id']
            assert (await client.get('/v1/files/'+fid)).content == b'abc\x00def'
            sent = await client.post('/v1/messages', json={'type': 'file', 'reply_to': 1, 'file_id': fid}, headers={'Idempotency-Key': 'file-send'})
            assert (await completed(client, sent.json()['request_id']))['state'] == 'sent'
            assert qq.uploads[0][1] == b'abc\x00def'
            assert qq.sent[0][1]['media']['file_info'] == 'media-1'
            assert (await client.post('/v1/files', files={'file': ('too-large', b'x'*17)})).status_code == 413
    asyncio.run(run())


def test_attachment_metadata_and_bytes_are_delivered_without_losing_raw(tmp_path, monkeypatch):
    async def run():
        async with server(tmp_path) as (relay, qq, client):
            event = message(content='', attachments=[{'filename': 'test.pdf', 'url': 'https://example.org/f', 'size': 3}])
            relay.enqueue(event, 'sid', 2)
            item = (await client.get('/v1/events')).json()['events'][0]
            assert item['raw'] == event and item['content'] == ''
            fid = item['attachments'][0]['file_id']
            assert (await client.get('/v1/files/'+fid)).status_code == 409
            monkeypatch.setattr('qq_relay.files.download', lambda url, path, limit: path.write_bytes(b'pdf'))
            relay.files.fetch(relay.store.file(fid))
            assert (await client.get('/v1/files/'+fid)).content == b'pdf'
    asyncio.run(run())


def test_unknown_network_outcome_is_not_reported_as_sent(tmp_path):
    from qq_relay.qq import QQError
    async def run():
        async with server(tmp_path) as (relay, qq, client):
            async def fail(*args): raise QQError(0)
            qq.send = fail
            relay.enqueue(message(), 'sid', 2)
            response = await client.post('/v1/messages', json={'type': 'text', 'reply_to': 1, 'content': 'x'}, headers={'Idempotency-Key': 'unknown'})
            assert (await completed(client, response.json()['request_id']))['state'] == 'unknown'
    asyncio.run(run())


def test_binding_redacted_and_old_reply_does_not_fall_back_to_proactive(tmp_path):
    async def run():
        async with server(tmp_path) as (relay, qq, client):
            code = relay.pair_code
            relay.enqueue(message('bind', '/relay-bind ' + code), 'sid', 2)
            assert not relay.pair_code
            assert (await client.get('/v1/events')).json()['events'] == []
            assert code.encode() not in relay.store.path.read_bytes()
            relay.enqueue(message('old', timestamp='2020-01-01T00:00:00Z'), 'sid', 3)
            result = await client.post('/v1/messages', json={'type':'text','reply_to':1,'content':'old'}, headers={'Idempotency-Key':'old'})
            assert result.status_code == 409 and result.json()['error'] == 'reply_expired'
            assert not qq.sent
    asyncio.run(run())


def test_quota_failure_keeps_raw_attachment_and_retries_sent_key_after_expiry(tmp_path):
    async def run():
        async with server(tmp_path, file_limit=16, file_quota=16) as (relay, qq, client):
            relay.enqueue(message(attachments=[{'url':'https://example.org/a','size':17}]), 'sid', 2)
            event = (await client.get('/v1/events')).json()['events'][0]
            fid = event['attachments'][0]['file_id']
            info = (await client.get('/v1/files/'+fid+'?info=1')).json()
            assert info['state'] == 'failed' and info['error'] == 'file_too_large'
            body = {'type':'text', 'reply_to':1, 'content':'ok'}
            r = await client.post('/v1/messages', json=body, headers={'Idempotency-Key':'keep'})
            rid = r.json()['request_id']
            await completed(client, rid)
            with relay.store.connect() as db: db.execute('DELETE FROM events')
            retry = await client.post('/v1/messages', json=body, headers={'Idempotency-Key':'keep'})
            assert retry.status_code == 202 and retry.json()['request_id'] == rid
            assert len(qq.sent) == 1
    asyncio.run(run())
