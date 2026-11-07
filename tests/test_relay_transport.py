import asyncio
import json
import pytest
import httpx


def test_send_preserves_payload_and_returns_receipt_after_retry():
    from qq_relay.qq import QQClient
    seen = []
    def handler(request):
        if request.url.path.endswith('getAppAccessToken'):
            return httpx.Response(200, json={'access_token': 'fake-token', 'expires_in': 7200})
        seen.append(json.loads(request.content))
        return httpx.Response(503, json={}) if len(seen) == 1 else httpx.Response(200, json={'id': 'sent-id'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await QQClient('app', 'secret', client=client, retry_delay=0).send('alice',
                {'content': '  version 1.2 https://example.com\n', 'msg_type': 0, 'msg_id': 'm1', 'msg_seq': 2})
    assert asyncio.run(run()) == {'id': 'sent-id'}
    assert seen[0] == seen[1]
    assert seen[1]['content'] == '  version 1.2 https://example.com\n'


@pytest.mark.parametrize('first_index',[0,1])
def test_upload_sends_exact_parts_then_merges(tmp_path, monkeypatch,first_index):
    from qq_relay import qq
    source = tmp_path / 'file.bin'
    source.write_bytes(b'abcdef')
    put = []
    monkeypatch.setattr(qq, 'put_part', lambda url, block: put.append((url, block)))
    calls = []
    def handler(request):
        if request.url.path.endswith('getAppAccessToken'):
            return httpx.Response(200, json={'access_token': 'fake-token', 'expires_in': 7200})
        body = json.loads(request.content)
        calls.append((request.url.path, body))
        if request.url.path.endswith('upload_prepare'):
            return httpx.Response(200, json={'upload_id': 'upload-1', 'block_size': '3', 'parts': [
                {'index': first_index, 'block_size': '3', 'presigned_url': 'https://example.com/part0'},
                {'index': first_index+1, 'block_size': '3', 'presigned_url': 'https://example.com/part1'}]})
        return httpx.Response(200, json={'file_info': 'opaque-media', 'ttl': 300} if request.url.path.endswith('/files') else {})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await qq.QQClient('app', 'secret', client=client).upload('alice', source, 'file.bin', 'application/octet-stream')
    assert asyncio.run(run())['file_info'] == 'opaque-media'
    assert [block for _, block in put] == [b'abc', b'def']
    assert calls[0][1]['file_size'] == '6'
    assert [body['part_index'] for path, body in calls if path.endswith('upload_part_finish')] == [first_index,first_index+1]
    assert calls[-1][1]['srv_send_msg'] is False


@pytest.mark.parametrize('indexes',[[2,3],[0,0],[1,1],[0,2],[1,0],[True,2],[0,True]])
def test_upload_rejects_invalid_or_mixed_part_indexes(tmp_path,monkeypatch,indexes):
    from qq_relay import qq
    source=tmp_path/'file.bin'; source.write_bytes(b'abcdef')
    calls=[]
    monkeypatch.setattr(qq,'put_part',lambda url,block:None)
    def handler(request):
        if request.url.path.endswith('getAppAccessToken'):
            return httpx.Response(200,json={'access_token':'fake-token','expires_in':7200})
        calls.append(request.url.path)
        if request.url.path.endswith('upload_prepare'):
            return httpx.Response(200,json={'upload_id':'upload-1','block_size':'3','parts':[
                {'index':value,'block_size':'3','presigned_url':'https://example.com/part'+str(offset)}
                for offset,value in enumerate(indexes)]})
        return httpx.Response(200,json={'file_info':'opaque-media'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(qq.QQError):
                await qq.QQClient('app','secret',client=client).upload('alice',source,'file.bin','application/octet-stream')
    asyncio.run(run())
    assert not any(path.endswith('/files') for path in calls)


@pytest.mark.parametrize('mime',['image/png','image/jpeg'])
def test_small_image_uses_direct_data_upload_without_signed_part_dns(tmp_path,monkeypatch,mime):
    import base64
    from qq_relay import qq
    raw=b'synthetic-image-bytes'
    source=tmp_path/'image'; source.write_bytes(raw)
    requests=[]
    def no_part(*args): pytest.fail('Small image must not use signed storage URLs')
    monkeypatch.setattr(qq,'put_part',no_part)
    def handler(request):
        if request.url.path.endswith('getAppAccessToken'):
            return httpx.Response(200,json={'access_token':'fake-token','expires_in':7200})
        requests.append((request.url.path,json.loads(request.content)))
        assert request.url.path.endswith('/files')
        return httpx.Response(200,json={'file_info':'direct-media','ttl':86400})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await qq.QQClient('app','secret',client=client).upload('alice',source,'generated.png',mime)
    assert asyncio.run(run())['file_info']=='direct-media'
    assert len(requests)==1
    body=requests[0][1]
    assert base64.b64decode(body['file_data'],validate=True)==raw
    assert body['file_type']==1 and body['srv_send_msg'] is False
    assert body['file_name']=='generated.png' and 'upload_id' not in body


def test_large_image_uses_parts_instead_of_oversized_direct_data(tmp_path,monkeypatch):
    from qq_relay import qq
    raw=b'x'*5_000_001
    source=tmp_path/'large.png'; source.write_bytes(raw)
    puts=[]; calls=[]
    monkeypatch.setattr(qq,'put_part',lambda url,block:puts.append(block))
    def handler(request):
        if request.url.path.endswith('getAppAccessToken'):
            return httpx.Response(200,json={'access_token':'fake-token','expires_in':7200})
        body=json.loads(request.content); calls.append(body)
        if request.url.path.endswith('upload_prepare'):
            return httpx.Response(200,json={'upload_id':'large-upload','block_size':'5000001','parts':[
                {'index':1,'block_size':'5000001','presigned_url':'https://example.com/part1'}]})
        return httpx.Response(200,json={'file_info':'large-media'} if request.url.path.endswith('/files') else {})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await qq.QQClient('app','secret',client=client).upload('alice',source,'large.png','image/png')
    assert asyncio.run(run())['file_info']=='large-media'
    assert puts==[raw] and all('file_data' not in body for body in calls)
    assert calls[-1]['upload_id']=='large-upload' and calls[-1]['srv_send_msg'] is False


def test_gateway_uses_durable_checkpoint_and_commits_ready(tmp_path):
    from qq_relay.qq import Gateway
    from qq_relay.store import Store
    store = Store(tmp_path / 'relay.sqlite')
    store.ready('old-session', 5)
    class Sink:
        checkpoint = store.checkpoint
        ready = store.ready
        reset_checkpoint = store.reset_checkpoint
        def enqueue(self, event, sid, seq):
            return store.ingest('app', event, sid, seq)
    class QQ:
        async def token(self): return 'fake'
    class WS:
        async def send(self, data): self.last = json.loads(data)
    async def run():
        statuses = []
        gw = Gateway(QQ(), Sink(), on_status=lambda state, detail='': statuses.append(state))
        ws = WS()
        await gw.dispatch(ws, {'op': 10, 'd': {'heartbeat_interval': 1000}})
        assert ws.last['op'] == 6 and ws.last['d']['seq'] == 5 and not statuses
        await gw.dispatch(ws, {'op': 0, 's': 6, 't': 'READY', 'd': {'session_id': 'new-session'}})
        assert store.checkpoint() == ('new-session', 6) and statuses == ['online']
        with pytest.raises(ConnectionError):
            await gw.dispatch(ws, {'op': 9})
        assert store.checkpoint() == (None, None)
        assert store.status()['recovery_gap']
    asyncio.run(run())


def test_file_path_never_uses_supplied_filename_and_download_failure_is_safe(tmp_path, monkeypatch):
    from qq_relay.files import Files
    from qq_relay.store import Store, RelayError
    from qq_relay.config import Settings
    store = Store(tmp_path / 'relay.sqlite')
    files = Files(store, Settings(tmp_path))
    row = store.add_file('../../outside.txt', 3, 'file', url='https://example.com/a')
    def fake_download(url, dest, limit): dest.write_bytes(b'abc')
    monkeypatch.setattr('qq_relay.files.download', fake_download)
    files.fetch(row)
    assert files.path(row['file_id']).read_bytes() == b'abc'
    assert not (tmp_path.parent / 'outside.txt').exists()
    with pytest.raises(RelayError): files.path('../../outside.txt')
    row2 = store.add_file('b', 3, 'file', url='http://127.0.0.1/private')
    def bad(*a): raise RuntimeError('signed-secret-url')
    monkeypatch.setattr('qq_relay.files.download', bad)
    files.fetch(row2)
    assert store.file(row2['file_id'])['error'] == 'download_failed:RuntimeError'


@pytest.mark.parametrize('url', ['http://127.0.0.1/x', 'http://192.168.1.1/x', 'file:///c:/secret', 'https://u:p@example.com/x'])
def test_download_rejects_nonpublic_or_credential_urls(url):
    from qq_relay.network import resolve_public
    with pytest.raises(ValueError): resolve_public(url)
