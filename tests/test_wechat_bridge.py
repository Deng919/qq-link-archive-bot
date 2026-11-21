import pytest
from qq_relay.wechat_native.receive import ReceiveAdapter


def test_key_cache_never_falls_back_to_plaintext(monkeypatch):
    import sys
    from types import SimpleNamespace
    from qq_relay.wechat_native.database import _protect_key_cache, _unprotect_key_cache
    def unavailable(*args): raise OSError('synthetic failure')
    monkeypatch.setitem(sys.modules, 'win32crypt', SimpleNamespace(CryptProtectData=unavailable))
    with pytest.raises(RuntimeError, match='key_cache_protection_failed'):
        _protect_key_cache(b'synthetic-test-payload')
    with pytest.raises(RuntimeError, match='plaintext_key_cache_rejected'):
        _unprotect_key_cache(b'synthetic-test-payload')


def test_card_normalization_keeps_link_and_does_not_fetch():
    from qq_relay.wechat_native.backend import normalize_content
    xml = '<msg><appmsg><type>5</type><title>Title</title><des>Description</des><url>https://example.org/?a=1&amp;b=2</url></appmsg></msg>'
    text, metadata = normalize_content(xml, 49)
    assert text == 'Title\nDescription\nhttps://example.org/?a=1&b=2'
    assert metadata['kind'] == 'link'
    assert metadata['subtype'] == 5


def test_unknown_card_remains_available_and_xml_entities_rejected():
    from qq_relay.wechat_native.backend import normalize_content
    xml = '<msg><appmsg><type>33</type><title>Mini</title></appmsg></msg>'
    text, metadata = normalize_content(xml, 49)
    assert 'Mini' in text and metadata['subtype'] == 33
    text, metadata = normalize_content('<!DOCTYPE foo [<!ENTITY a "bad">]><msg>&a;</msg>', 49)
    assert metadata['kind'] == 'unparsed'


def test_receive_sink_failure_rolls_back_cursor_and_delivery(tmp_path):
    import importlib.util
    # The synthetic receive fixtures exercise real SQLite, never a live account.
    spec = importlib.util.spec_from_file_location('fixtures', __file__.replace('test_wechat_bridge.py','test_wechat_receive.py'))
    fixtures = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixtures)
    db = fixtures.SQLiteDBDouble(); db.add_shard('a'); db.add('a',1,1)
    adapter = ReceiveAdapter(db, str(tmp_path/'receive.sqlite'))
    def sink(connection, messages):
        assert messages[0]['local_id'] == 1
        raise RuntimeError('delivery_failed')
    with pytest.raises(RuntimeError): adapter.poll(fixtures.USER,include_history=True,sink=sink)
    assert len(adapter.poll(fixtures.USER,include_history=True)) == 1
    adapter.close(); db.close()


def test_native_hook_waits_for_task_thread_and_confirms_server_id(monkeypatch):
    import sys, time
    from types import SimpleNamespace
    from qq_relay.wechat_native import send
    calls=[]
    class Exports:
        entered=False
        polls=0
        def check(self,*args): pass
        def send_text(self,*args): calls.append('armed')
        def status(self):
            self.polls+=1
            self.entered=self.polls>=2
            return {'entered':self.entered,'disposed':self.entered}
        def cancel(self): calls.append('cancel')
        def release(self): calls.append('release')
    exports=Exports()
    script=SimpleNamespace(exports_sync=exports,load=lambda:None,
        unload=lambda:calls.append('unload'),eternalize=lambda:calls.append('eternalize'))
    session=SimpleNamespace(create_script=lambda code:script,detach=lambda:None)
    class DB:
        reads=0
        def get_messages(self,*args,**kwargs):
            self.reads+=1
            if not exports.entered: return []
            return [dict(shard='a',local_id=1,sender_username='owner',create_time=time.time(),content='synthetic')]
        def get_message_row(self,*args,**kwargs): return {'server_id':1}
    backend=SimpleNamespace(pid=1,peer='peer',owner='owner',guard=lambda:None,db=DB())
    monkeypatch.setitem(sys.modules,'frida',SimpleNamespace(attach=lambda pid:session))
    monkeypatch.setitem(sys.modules,'pefile',SimpleNamespace(PE=lambda *a,**kw:SimpleNamespace(get_data=lambda *a:b'x'*24)))
    monkeypatch.setattr(send.time,'sleep',lambda delay:None)
    assert send.send_native(backend,content='synthetic')=={'verified':True}
    assert calls==['armed','release','unload']


def test_receive_source_read_does_not_hold_shared_outbox_write_lock(tmp_path):
    import threading, sqlite3
    from qq_relay.store import Store
    store=Store(tmp_path/'relay.sqlite')
    entered=threading.Event(); release=threading.Event(); errors=[]
    class SlowDB:
        account_dir=str(tmp_path/'synthetic-account')
        def _run_msg_query(self,user,build):
            entered.set()
            if not release.wait(5): raise RuntimeError('test_timeout')
            return None
    def poll():
        adapter=None
        try:
            adapter=ReceiveAdapter(SlowDB(),str(store.path));adapter.poll('synthetic-peer')
        except Exception as exc: errors.append(exc)
        finally:
            if adapter:adapter.close()
    thread=threading.Thread(target=poll);thread.start()
    try:
        assert entered.wait(3)
        with sqlite3.connect(store.path,timeout=.1) as connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute("INSERT OR REPLACE INTO meta VALUES ('synthetic-concurrent','true')")
    finally:
        release.set();thread.join(5)
    assert not errors and not thread.is_alive()


def test_native_http_bridge_remains_responsive_and_owns_backend_thread(tmp_path, monkeypatch):
    import asyncio, json, threading
    import httpx
    from qq_relay.wechat_native import server, backend
    entered=threading.Event();release=threading.Event();threads=[]
    def mark(): threads.append(threading.get_ident())
    class FakeBackend:
        peer='synthetic-peer'
        def __init__(self,*args): mark()
        def attach_store(self,store): mark()
        def poll_store(self,store): mark()
        def send_text(self,*args,**kwargs):
            mark();entered.set()
            assert release.wait(3)
            return {'verified':True}
        def close(self): mark()
    monkeypatch.setattr(backend,'NativeBackend',FakeBackend)
    monkeypatch.setattr(server,'_protect',lambda payload,*args:payload)
    async def run():
        task=asyncio.create_task(server.serve({'data_dir':str(tmp_path),'port':0,
            'expected_nickname':'synthetic','target_nickname':'synthetic'}))
        try:
            for _ in range(100):
                if (tmp_path/'bridge-status.json').exists(): break
                if task.done(): await task
                await asyncio.sleep(.01)
            status=json.loads((tmp_path/'bridge-status.json').read_text())
            key=(tmp_path/'bridge-key.dpapi').read_text()
            async with httpx.AsyncClient(base_url=status['url'],headers={'Authorization':'Bearer '+key},trust_env=False) as client:
                response=await client.post('/v1/messages',headers={'Idempotency-Key':'synthetic-send'},json={
                    'type':'text','mode':'proactive','platform':'wechat','target':'synthetic-peer','content':'synthetic'})
                response.raise_for_status();rid=response.json()['request_id']
                for _ in range(100):
                    if entered.is_set():break
                    await asyncio.sleep(.01)
                assert entered.is_set()
                # This request must finish while the native send is still blocked.
                status=await asyncio.wait_for(client.get('/v1/status'),1)
                assert status.status_code==200 and not release.is_set()
                release.set()
                for _ in range(100):
                    receipt=(await client.get('/v1/messages/'+rid)).json()
                    if receipt['state']=='sent':break
                    await asyncio.sleep(.01)
                assert receipt['state']=='sent' and receipt['result']['verified']
        finally:
            release.set();task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())
    assert len(set(threads))==1 and threads[0]!=threading.get_ident()
