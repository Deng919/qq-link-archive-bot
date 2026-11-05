"""Regression cases from the second review: retention versus readers/workers."""
import os
import threading
import time
import pytest
from qq_relay.config import Settings
from qq_relay.files import Files
from qq_relay.store import Store, RelayError


def test_cursor_read_uses_one_snapshot_during_retention_cleanup(tmp_path, monkeypatch):
    store = Store(tmp_path/'relay.sqlite')
    for i in (1, 2):
        store.ingest('app', {'d':{'id':str(i),'author':{'user_openid':'alice'}}}, 'sid', i)
    with store.connect() as db:
        db.execute('UPDATE events SET created=? WHERE id=1', (time.time()-8*86400,))
    original = store._get
    reached, cleaned = threading.Event(), threading.Event()
    result, errors = [], []
    def interleaved(db, key, default=None):
        value = original(db,key,default)
        if key == 'floor' and threading.current_thread().name == 'cursor-reader':
            reached.set()
            assert cleaned.wait(3)
        return value
    monkeypatch.setattr(store, '_get', interleaved)
    def read():
        try: result.append(store.events(0))
        except BaseException as exc: errors.append(exc)
    reader = threading.Thread(target=read,name='cursor-reader')
    reader.start()
    try:
        assert reached.wait(3)
        store.cleanup()
    finally:
        cleaned.set(); reader.join(3)
    assert not reader.is_alive() and not errors
    # A read that began before cleanup must include the pre-cleanup prefix.
    assert [item['event_id'] for item in result[0]['events']] == [1, 2]
    with pytest.raises(RelayError) as expired: store.events(0)
    assert expired.value.status == 410


def test_expired_selected_attachment_is_not_downloaded_or_leaked(tmp_path, monkeypatch):
    store = Store(tmp_path/'relay.sqlite',file_limit=3,file_quota=3)
    files = Files(store,Settings(tmp_path,file_limit=3,file_quota=3))
    row = store.add_file('file',3,'binary',url='https://example.org/file')
    selected = store.pending_files()[0]
    with store.connect() as db: db.execute('UPDATE files SET created=?',(time.time()-8*86400,))
    files.cleanup()
    def download(*args): pytest.fail('expired attachment reached network')
    monkeypatch.setattr('qq_relay.files.download',download)
    files.fetch(selected)
    assert store.file(row['file_id'])['state'] == 'expired'
    assert not files.path(row['file_id']).exists()
    assert store.add_file('new',3,'binary')['size'] == 3


@pytest.mark.skipif(os.name != 'nt',reason='Windows file sharing locks')
def test_locked_expired_file_is_retried_and_keeps_quota_reserved(tmp_path):
    store = Store(tmp_path/'relay.sqlite',file_limit=3,file_quota=3)
    files = Files(store,Settings(tmp_path,file_limit=3,file_quota=3))
    row = store.add_file('file',3,'binary',state='ready')
    path = files.path(row['file_id']); path.write_bytes(b'abc')
    with store.connect() as db: db.execute('UPDATE files SET created=?',(time.time()-8*86400,))
    with path.open('rb'):
        files.cleanup()  # sharing violation is retryable, never fatal to maintenance
        assert path.exists() and store.file(row['file_id'])['state'] == 'expired'
        with pytest.raises(RelayError): store.add_file('new',3,'binary')
    files.cleanup()
    assert not path.exists()
    assert store.add_file('new',3,'binary')['size'] == 3

