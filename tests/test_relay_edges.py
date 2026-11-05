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

