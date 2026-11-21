import json
import asyncio
import time
import httpx


def wechat_event(message_id="wx-1", *, sender="wechat-peer", content="https://example.org/article"):
    return {
        "platform": "wechat",
        "account": "wechat-account",
        "scene": "c2c",
        "sender": sender,
        "message_id": message_id,
        "timestamp": None,
        "received_at": time.time(),
        "content": content,
        "attachments": [],
        "raw": {"kind": "wechat", "message_id": message_id},
    }


def test_normalized_wechat_event_is_deduplicated_and_keeps_link_payload(tmp_path):
    from qq_relay.store import Store

    store = Store(tmp_path / "relay.sqlite")
    event = wechat_event()

    assert store.ingest_normalized(event) == 1
    assert store.ingest_normalized(event) is None
    saved = store.event(1)
    assert saved["platform"] == "wechat"
    assert saved["content"] == "https://example.org/article"
    assert saved["raw"]["kind"] == "wechat"


def test_legacy_outgoing_rows_default_to_qq_and_new_rows_keep_platform(tmp_path):
    from qq_relay.store import Store

    store = Store(tmp_path / "relay.sqlite")
    legacy = store.enqueue_message("legacy", {"content": "old"}, "alice", "qq-msg")
    current = store.enqueue_message(
        "wechat", {"content": "new"}, "wechat-peer", "wx-msg", platform="wechat"
    )

    assert store.message(legacy["request_id"])["platform"] == "qq"
    assert store.message(current["request_id"])["platform"] == "wechat"


def test_normalized_event_rejects_missing_identity(tmp_path):
    import pytest
    from qq_relay.store import RelayError, Store

    store = Store(tmp_path / "relay.sqlite")
    event = wechat_event()
    event.pop("message_id")
    with pytest.raises(RelayError) as exc:
        store.ingest_normalized(event)
    assert exc.value.code == "invalid_normalized_event"


def test_reply_routes_to_wechat_channel_and_keeps_qq_route(tmp_path):
    from qq_relay.service import Relay
    from qq_relay.config import Settings

    class QQ:
        def __init__(self): self.sent = []
        async def send(self, target, payload):
            self.sent.append((target, payload))
            return {"channel": "qq"}

    class WeChat:
        def __init__(self): self.sent = []
        async def send_text(self, target, content, *, reply_to, msg_seq, request_id):
            self.sent.append((target, content, reply_to, msg_seq))
            return {"channel": "wechat"}
        def status(self): return {"enabled": True, "online": True}

    qq, wechat = QQ(), WeChat()
    relay = Relay(Settings(tmp_path, app_id="app", app_secret="secret", wechat_allowed=('wechat-peer',)), qq, wechat=wechat)
    relay.store.allow("wechat-peer")
    relay.store.allow("alice")
    wx_id = relay.store.ingest_normalized(wechat_event())
    qq_event = {'d': {'id': 'qq-1', 'author': {'user_openid': 'alice'}, 'content': 'qq'}}
    relay.enqueue(qq_event, 'sid', 1)
    wx_out = relay.send({'type': 'text', 'reply_to': wx_id, 'content': '微信回复'}, 'wx-key')
    qq_out = relay.send({'type': 'text', 'reply_to': 2, 'content': 'QQ回复'}, 'qq-key')

    async def run():
        task = asyncio.create_task(relay.sender())
        try:
            for _ in range(100):
                if relay.store.message(wx_out['request_id'])['state'] == 'sent' and relay.store.message(qq_out['request_id'])['state'] == 'sent':
                    return
                await asyncio.sleep(.01)
            raise AssertionError('sends did not finish')
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())
    assert wechat.sent == [('wechat-peer', '微信回复', 'wx-1', 1)]
    assert qq.sent[0][0] == 'alice' and qq.sent[0][1]['content'] == 'QQ回复'


def test_http_wechat_provider_polls_and_sends_with_idempotency_key():
    from qq_relay.wechat import HttpWeChatProvider

    calls = []
    event = wechat_event()
    def handler(request):
        calls.append(request)
        if request.url.path == '/v1/status':return httpx.Response(200,json={'stream_id':'adapter-a','online':True})
        if request.method == 'GET':
            return httpx.Response(200, json={'events': [dict(event,event_id=4)], 'next_cursor': 4})
        return httpx.Response(202, json={'state': 'sent', 'request_id': 'a'*32})

    async def run():
        async with httpx.AsyncClient(base_url='http://127.0.0.1:19123', transport=httpx.MockTransport(handler)) as client:
            provider = HttpWeChatProvider('http://127.0.0.1:19123', 'w' * 24, client=client)
            events, cursor = await provider.poll(3)
            result = await provider.send_text('wechat-peer', '答复', reply_to='wx-1', msg_seq=2, request_id='relay-request')
            return events, cursor, result

    events, cursor, result = asyncio.run(run())
    assert events == [dict(event,event_id=4)] and cursor == 4 and result['state'] == 'sent'
    assert calls[2].headers['Idempotency-Key'] == 'relay-request'


def test_wechat_pump_persists_its_cursor(tmp_path):
    from qq_relay.service import Relay
    from qq_relay.config import Settings

    class Provider:
        stream_id = 'adapter-a'
        def __init__(self): self.calls = 0
        async def poll(self, after):
            self.calls += 1
            if self.calls == 1: return [wechat_event()], 7
            await asyncio.sleep(60)
            return [], after
        async def send_text(self, *args, **kwargs): return {}
        def status(self): return {'enabled': True, 'online': True}
        async def close(self): pass

    async def run():
        provider = Provider()
        relay = Relay(Settings(tmp_path, app_id='app', app_secret='secret', wechat_allowed=('wechat-peer',)), None, wechat=provider)
        task = asyncio.create_task(relay.wechat_pump())
        for _ in range(100):
            if relay.store.channel_cursor('wechat') == 7: break
            await asyncio.sleep(.01)
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        return relay.store.events(0)['events']

    events = asyncio.run(run())
    assert events[0]['platform'] == 'wechat'


def test_batch_cursor_rolls_back_on_capacity_failure_and_stream_change(tmp_path):
    import pytest
    from qq_relay.store import Store, RelayError
    store=Store(tmp_path/'relay.sqlite',event_bytes=1024)
    first=wechat_event('first')
    store.ingest_channel_batch('wechat','source-a',[first],1)
    with pytest.raises(RelayError):
        store.ingest_channel_batch('wechat','source-a',[wechat_event('second',content='x'*2000)],2)
    assert store.channel_cursor('wechat')==1
    assert len(store.events(0)['events'])==1
    with pytest.raises(RelayError) as exc:
        store.ingest_channel_batch('wechat','source-b',[],2)
    assert exc.value.code=='channel_stream_changed'
    assert store.channel_cursor('wechat')==1


def test_qq_allowlist_does_not_authorize_wechat_identity(tmp_path):
    import pytest
    from qq_relay.service import Relay
    from qq_relay.config import Settings
    from qq_relay.store import RelayError
    relay=Relay(Settings(tmp_path,allowed=('wechat-peer',)),None,wechat=object())
    eid=relay.store.ingest_normalized(wechat_event())
    with pytest.raises(RelayError) as exc:relay.send({'type':'text','content':'answer','reply_to':eid},'key')
    assert exc.value.code=='target_not_allowed'


def test_queued_wechat_receipt_is_polled_to_sent_and_unknown_is_not_sent():
    from qq_relay.wechat import HttpWeChatProvider
    from qq_relay.channels import ChannelError
    import pytest
    calls=[]
    async def run(final_state):
        def handler(request):
            calls.append(request.method)
            return httpx.Response(202 if request.method=='POST' else 200,
                json={'state':'queued' if request.method=='POST' else final_state,'request_id':'b'*32})
        async with httpx.AsyncClient(base_url='http://127.0.0.1',transport=httpx.MockTransport(handler)) as client:
            provider=HttpWeChatProvider('http://127.0.0.1','w'*24,client=client)
            provider.stream_id='source-a'
            return await provider.send_text('peer','answer',reply_to='in',msg_seq=1,request_id='same-key')
    assert asyncio.run(run('sent'))['state']=='sent'
    assert calls==['POST','GET']
    calls.clear()
    with pytest.raises(ChannelError) as exc:
        asyncio.run(run('unknown'))
    assert exc.value.code=='send_unknown' and exc.value.uncertain is True
    assert calls==['POST','GET']


def test_adapter_response_size_limit_stops_reading_and_closes_stream():
    import pytest
    from qq_relay.channels import ChannelError
    from qq_relay.wechat import HttpWeChatProvider

    class OversizedResponse(httpx.AsyncByteStream):
        def __init__(self):
            self.blocks = 0
            self.closed = False
        async def __aiter__(self):
            for block in [b'{"text":"'] + [b'x' * 65536] * 65 + [b'"}']:
                self.blocks += 1
                yield block
        async def aclose(self):
            self.closed = True

    async def run(method):
        stream = OversizedResponse()
        def handler(request):
            return httpx.Response(200, stream=stream)
        async with httpx.AsyncClient(base_url='http://127.0.0.1', transport=httpx.MockTransport(handler)) as client:
            provider = HttpWeChatProvider('http://127.0.0.1', 'w' * 24, client=client)
            with pytest.raises(ChannelError) as exc:
                await provider._json(method, '/synthetic')
            assert exc.value.uncertain is (method == 'POST')
            assert stream.closed
            assert stream.blocks < 67, 'oversized response was read to its end'
    asyncio.run(run('GET'))
    asyncio.run(run('POST'))


def test_outgoing_idempotency_rejects_different_channel(tmp_path):
    import pytest
    from qq_relay.store import Store,RelayError
    store=Store(tmp_path/'relay.sqlite')
    store.enqueue_message('same',{'content':'x'},'peer','mid',platform='qq')
    with pytest.raises(RelayError):store.enqueue_message('same',{'content':'x'},'peer','mid',platform='wechat')
