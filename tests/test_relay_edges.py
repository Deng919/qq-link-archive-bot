import asyncio
from dataclasses import replace
import json
import time
import httpx
import pytest
from qq_relay.config import Settings
from qq_relay.store import Store, RelayError


def test_uncertain_proactive_send_is_not_retried_and_untrusted_codes_are_safe():
    from qq_relay.qq import QQClient, QQError
    sends = []
    def handler(request):
        if request.url.path.endswith('getAppAccessToken'):
            return httpx.Response(200,json={'access_token':'fake','expires_in':7200})
        sends.append(request)
        raise httpx.ReadTimeout('private signed message')
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(QQError):
                await QQClient('app','secret',client=client,retry_delay=0).send('alice',{'content':'x','msg_type':0})
    asyncio.run(run())
    assert len(sends) == 1
    assert QQError(400, 'private-response-body').code is None


def test_binding_enabled_only_when_requested_and_allowlist_can_be_revoked(tmp_path):
    from qq_relay.service import Relay
    config = Settings(tmp_path, allowed=('alice',))
    relay = Relay(config, None)
    # Constructing a transport must not open an undisclosed pairing window.
    assert not relay.pair_code
    relay.store.allow('bound-via-qq')
    relay.store.set_configured_allowed(())
    assert not relay.store.is_allowed('alice')
    assert relay.store.is_allowed('bound-via-qq')


def test_cleanup_protects_files_referenced_by_queued_send_and_removes_old_failed_metadata(tmp_path):
    store = Store(tmp_path/'relay.sqlite')
    row = store.add_file('file',3,'binary',state='ready')
    store.enqueue_message('pending',{'type':'file','file_id':row['file_id']},'alice','m')
    with store.connect() as db: db.execute('UPDATE files SET created=?',(time.time()-8*86400,))
    assert row['file_id'] not in store.cleanup()
    store.finish_message(store.claim_message()['request_id'],'failed')
    assert row['file_id'] in store.cleanup()
    assert store.file(row['file_id'])['state'] == 'expired'


def test_schema_upgrade_and_malformed_optional_fields_preserve_raw(tmp_path):
    store = Store(tmp_path/'relay.sqlite')
    raw = {'d':{'id':'m','author':{'user_openid':'alice'},'attachments':None,'message_scene':None,'content':''}}
    store.ingest('app',raw,'sid',1)
    assert store.events()['events'][0]['raw'] == raw
    # Event capacity rollback must also rollback the reserved attachment row.
    store.event_bytes = 1
    raw = {'d':{'id':'m2','author':{'user_openid':'alice'},'attachments':[{'url':'https://example.org','size':3}]}}
    with pytest.raises(RelayError): store.ingest('app',raw,'sid',2)
    assert store.pending_files() == [] and store.checkpoint() == ('sid',1)


def test_earlier_uncertain_send_remains_unknown_after_later_definite_error(tmp_path):
    from qq_relay.service import Relay
    from qq_relay.qq import QQClient
    async def run():
        calls = []
        def handler(request):
            if request.url.path.endswith('getAppAccessToken'):
                return httpx.Response(200,json={'access_token':'fake','expires_in':7200})
            calls.append(request)
            if len(calls) == 1: raise httpx.ReadTimeout('incomplete receipt')
            return httpx.Response(400,json={'code':123})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            relay = Relay(Settings(tmp_path,'app','secret',allowed=('alice',)),QQClient('app','secret',client=client,retry_delay=0))
            relay.enqueue({'d':{'id':'m','author':{'user_openid':'alice'},'content':'x'}},'sid',1)
            row = relay.send({'type':'text','reply_to':1,'content':'reply'},'uncertain-chain')
            task = asyncio.create_task(relay.sender())
            try:
                for _ in range(50):
                    state = relay.store.message(row['request_id'])['state']
                    if state not in ('queued','sending'): break
                    await asyncio.sleep(.01)
                assert state == 'unknown'
            finally:
                task.cancel(); await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())


def test_startup_recovers_only_managed_crash_files_and_releases_disk(tmp_path):
    from qq_relay.files import Files
    store = Store(tmp_path/'relay.sqlite')
    files = Files(store,Settings(tmp_path))
    row = store.add_file('upload',3,'binary',state='uploading')
    files.path(row['file_id'],'.part').write_bytes(b'abc')
    files.path(row['file_id']).write_bytes(b'abc')
    (files.root/'user-note.txt').write_text('keep')
    good = store.add_file('ready',2,'binary',state='ready')
    files.path(good['file_id']).write_bytes(b'ok')
    store.recover(); files.recover()
    assert not files.path(row['file_id'],'.part').exists() and not files.path(row['file_id']).exists()
    assert files.path(good['file_id']).read_bytes() == b'ok'
    assert (files.root/'user-note.txt').read_text() == 'keep'


def test_queued_request_cannot_send_after_target_revoked(tmp_path):
    from qq_relay.service import Relay
    class QQ:
        async def send(self,*args): raise AssertionError('revoked target reached network')
    async def run():
        relay = Relay(Settings(tmp_path,allowed=('alice',)),QQ())
        row = relay.send({'type':'text','mode':'proactive','target':'alice','content':'x'},'revoked')
        relay.store.set_configured_allowed(())
        task = asyncio.create_task(relay.sender())
        try:
            await asyncio.sleep(.1)
            row = relay.store.message(row['request_id'])
            assert row['state'] == 'failed' and row['error'] == 'target_not_allowed'
        finally:
            task.cancel(); await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())


def test_different_qq_account_requires_separate_transport_data(tmp_path):
    from qq_relay.service import Relay
    first = Relay(Settings(tmp_path,'bot-a',allowed=('alice',)),None)
    first.enqueue({'d':{'id':'m','author':{'user_openid':'alice'},'content':'private'}},'sid',1)
    with pytest.raises(RelayError) as exc:
        Relay(Settings(tmp_path,'bot-b',allowed=('bob',)),None)
    assert exc.value.code == 'account_data_conflict'
    assert first.store.is_allowed('alice') and not first.store.is_allowed('bob')

