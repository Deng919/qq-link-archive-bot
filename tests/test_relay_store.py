import json
import time
import pytest


def raw(mid='m1'):
    return {'op': 0, 's': 7, 't': 'C2C_MESSAGE_CREATE', 'd': {
        'id': mid, 'author': {'user_openid': 'alice'}, 'content': '  hello. https://example.com\n',
        'attachments': [{'filename': '../report.pdf', 'url': 'https://example.com/file', 'size': 3}],
        'ark_data': {'fields': {'jump_url': 'https://example.org/'}},
        'msg_elements': [{'content': 'quoted'}], 'message_scene': {'ext': ['msg_idx=idx']}}}


def test_raw_events_survive_restart_and_checkpoint_is_atomic(tmp_path):
    from qq_relay.store import Store
    store = Store(tmp_path / 'relay.sqlite')
    event = raw()
    assert store.ingest('app', event, 'session', 7) == 1
    assert store.ingest('app', event, 'session', 8) is None
    restored = Store(store.path)
    item = restored.events(0, 10)['events'][0]
    assert item['raw'] == event
    assert item['content'] == '  hello. https://example.com\n'
    assert item['attachments'][0]['filename'] == '../report.pdf'
    assert restored.checkpoint() == ('session', 8)
    assert restored.events(0, 10) == restored.events(0, 10)
    assert restored.events(1, 10)['events'] == []


def test_purge_retains_gap_watermark_even_when_all_events_removed(tmp_path):
    from qq_relay.store import Store, RelayError
    store = Store(tmp_path / 'relay.sqlite')
    store.ingest('app', raw(), 'session', 7)
    store.cleanup(now=time.time() + 8 * 86400)
    with pytest.raises(RelayError) as exc:
        store.events(0, 10)
    assert exc.value.status == 410 and exc.value.details['oldest_cursor'] == 1
    assert Store(store.path).events(1, 10)['events'] == []


def test_outbox_idempotency_conflict_sequences_and_crash_recovery(tmp_path):
    from qq_relay.store import Store, RelayError
    store = Store(tmp_path / 'relay.sqlite')
    a = store.enqueue_message('key1', {'content': 'one'}, 'alice', 'm1')
    assert store.enqueue_message('key1', {'content': 'one'}, 'alice', 'm1')['request_id'] == a['request_id']
    with pytest.raises(RelayError) as exc:
        store.enqueue_message('key1', {'content': 'changed'}, 'alice', 'm1')
    assert exc.value.status == 409
    b = store.enqueue_message('key2', {'content': 'two'}, 'alice', 'm1')
    assert a['msg_seq'] == 1 and b['msg_seq'] == 2
    claimed = store.claim_message()
    assert claimed['request_id'] == a['request_id']
    restarted = Store(store.path)
    restarted.recover()
    assert restarted.message(a['request_id'])['state'] == 'unknown'
    assert restarted.claim_message()['request_id'] == b['request_id']


def test_capacity_failure_does_not_advance_gateway_cursor(tmp_path):
    from qq_relay.store import Store, RelayError
    store = Store(tmp_path / 'relay.sqlite', event_bytes=1200)
    store.ingest('app', raw(), 'session', 7)
    event = raw('m2')
    event['d']['content'] = 'x' * 2000
    with pytest.raises(RelayError):
        store.ingest('app', event, 'session', 9)
    assert store.checkpoint() == ('session', 7)


def test_file_records_enforce_reserved_quota_and_manage_ids(tmp_path):
    from qq_relay.store import Store, RelayError
    store = Store(tmp_path / 'relay.sqlite', file_quota=10)
    f = store.add_file('report.pdf', 6, 'application/pdf', url='https://example.org/file')
    assert f['state'] == 'pending' and '/' not in f['file_id']
    with pytest.raises(RelayError):
        store.add_file('second.pdf', 6, 'application/pdf')
    store.finish_file(f['file_id'], 'failed', error='download_failed')
    assert store.add_file('second.pdf', 6, 'application/pdf')['size'] == 6
