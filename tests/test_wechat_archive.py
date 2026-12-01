"""Synthetic group sources only; never touch a running Weixin process."""
import json
import base64
from pathlib import Path
import sqlite3
import struct
from unittest.mock import patch

import pytest

from qq_relay.wechat_native import database
from qq_relay.wechat_native.archive import FileOnlyDB, GroupArchive, _write_status
from test_wechat_receive import SQLiteDBDouble

GROUP = 'synthetic@chatroom'


def test_status_preserves_last_success_across_failures_and_legacy_files(tmp_path):
    path = tmp_path / 'status.json'
    for state in ('running', 'idle'):
        _write_status(tmp_path, state=state)
        success = json.loads(path.read_text(encoding='utf-8'))
        assert success['last_success_at'] == success['updated_at']
        for failed in ('paused', 'retrying'):
            _write_status(tmp_path, state=failed)
            assert json.loads(path.read_text(encoding='utf-8'))['last_success_at'] == success['updated_at']
        # Previous versions wrote only updated_at for successful polls.
        path.write_text(json.dumps({'state': state, 'updated_at': '2026-12-01T01:02:03+00:00'}))
        _write_status(tmp_path, state='paused')
        assert json.loads(path.read_text(encoding='utf-8'))['last_success_at'] == '2026-12-01T01:02:03+00:00'
    for previous in ('broken json', '[]', '{"state":"paused","updated_at":"2026-12-01T01:02:03+00:00"}',
                     '{"last_success_at":"invalid timestamp"}'):
        path.write_text(previous)
        _write_status(tmp_path, state='retrying')
        assert json.loads(path.read_text(encoding='utf-8'))['last_success_at'] is None
    path.unlink()
    _write_status(tmp_path, state='paused')
    assert json.loads(path.read_text(encoding='utf-8'))['last_success_at'] is None


class GroupDB(SQLiteDBDouble):
    def __init__(self):
        super().__init__()
        self.owner = 'synthetic-self'
        self.add_shard('a.db')
        self.contacts = {}
        self.contact_reads = 0

    def get_sender_names(self, senders):
        return FileOnlyDB.get_sender_names(self, senders)

    def _contact_conn(self):
        self.contact_reads += 1
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE contact(username TEXT,remark TEXT,nick_name TEXT)')
        conn.executemany('INSERT INTO contact VALUES(?,?,?)',
                         [(sender, *names) for sender, names in self.contacts.items()])
        return conn

    def get_self_info(self):
        return {'username': self.owner, 'nick_name': 'Synthetic'}

    def check_group(self, user):
        assert user == GROUP

    def _run_msg_query(self, user, build):
        self.queries.append(user)
        assert user == GROUP
        return build([(conn, 'Msg_synthetic') for conn in self.shards.values()])


@pytest.fixture
def db():
    result = GroupDB()
    yield result
    result.close()


def test_history_increment_restart_and_shard_sender(db, tmp_path):
    db.add('a.db', 1, 1, 'local history')
    db.add_shard('b.db')
    db.add('b.db', 1, 1, 'other shard')
    path = tmp_path / 'archive.sqlite'
    archive = GroupArchive(db, GROUP, path)
    assert archive.poll() == 2
    assert archive.poll() == 0
    archive.close()
    archive = GroupArchive(db, GROUP, path)
    db.add('a.db', 2, 2, 'incremental')
    assert archive.poll() == 1
    rows = archive.connection.execute('SELECT * FROM archive_messages ORDER BY shard,local_id').fetchall()
    assert len(rows) == 3
    assert {r['sender_id'] for r in rows} == {'sender-a.db', 'sender-b.db'}
    assert all(r['platform'] == 'wechat' and r['group_id'] == GROUP for r in rows)
    assert set(db.queries) == {GROUP}
    archive.close()


def test_sender_names_only_include_actual_senders_and_refresh_without_new_messages(db, tmp_path):
    db.contacts = {'sender-a.db': (' Synthetic remark ', 'Synthetic nickname'),
                   'sender-b.db': ('  ', ' Synthetic second '),
                   'unrelated-contact': ('Unrelated', 'Unused')}
    db.add('a.db', 1, 1)
    db.add('a.db', 2, 2)
    db.add_shard('b.db')
    db.add('b.db', 1, 1)
    archive = GroupArchive(db, GROUP, tmp_path / 'archive.sqlite')
    try:
        assert archive.poll() == 3
        assert db.contact_reads == 1
        names = [tuple(r) for r in archive.connection.execute(
            'SELECT group_id,sender_id,display_name FROM archive_sender_names ORDER BY sender_id')]
        assert names == [(GROUP, 'sender-a.db', 'Synthetic remark'),
                         (GROUP, 'sender-b.db', 'Synthetic second')]
        db.contacts['sender-a.db'] = (None, 'Updated nickname')
        db.contacts['sender-b.db'] = (' ', None)
        assert archive.poll() == 0
        assert db.contact_reads == 2
        assert [tuple(r) for r in archive.connection.execute(
            'SELECT sender_id,display_name FROM archive_sender_names')] == [
                ('sender-a.db', 'Updated nickname')]
        assert archive.connection.execute('SELECT COUNT(*) FROM archive_messages').fetchone()[0] == 3
    finally:
        archive.close()


def test_contact_snapshot_failure_rolls_back_messages_names_and_cursors(db, tmp_path):
    db.add('a.db', 1, 1)
    archive = GroupArchive(db, GROUP, tmp_path / 'archive.sqlite')
    try:
        with patch.object(db, '_contact_conn', return_value=None):
            with pytest.raises(RuntimeError, match='snapshot_incomplete'):
                archive.poll()
        for table in ('archive_messages', 'archive_sender_names', 'cursors', 'seen'):
            assert archive.connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
        db.contacts['sender-a.db'] = ('', 'Synthetic')
        assert archive.poll() == 1
    finally:
        archive.close()


def test_contact_names_batch_queries_and_empty_senders(db):
    db.contacts = {f'sender-{i}': ('', f'Synthetic {i}') for i in range(1100)}
    assert db.get_sender_names([]) == {}
    assert db.contact_reads == 0
    names = db.get_sender_names(list(db.contacts) + ['missing', ''])
    assert len(names) == 1100 and names['sender-1000'] == 'Synthetic 1000'
    assert db.contact_reads == 1


def test_old_archive_without_names_table_refreshes_existing_senders_on_reopen(db, tmp_path):
    path = tmp_path / 'archive.sqlite'
    db.add('a.db', 1, 1)
    archive = GroupArchive(db, GROUP, path)
    assert archive.poll() == 1
    binding = archive.connection.execute('SELECT sha256 FROM binding').fetchone()[0]
    archive.connection.execute('DROP TABLE archive_sender_names')
    archive.connection.commit()
    archive.close()
    db.contacts['sender-a.db'] = ('', 'Synthetic nickname')
    archive = GroupArchive(db, GROUP, path)
    try:
        assert archive.poll() == 0
        assert [tuple(row) for row in archive.connection.execute(
            'SELECT group_id,sender_id,display_name FROM archive_sender_names')] == [
                (GROUP, 'sender-a.db', 'Synthetic nickname')]
        assert archive.connection.execute('SELECT sha256 FROM binding').fetchone()[0] == binding
        assert archive.connection.execute('SELECT COUNT(*) FROM archive_messages').fetchone()[0] == 1
    finally:
        archive.close()


def test_failed_archive_transaction_retries_without_loss(db, tmp_path):
    db.add('a.db', 1, 1)
    archive = GroupArchive(db, GROUP, tmp_path / 'archive.sqlite')
    archive.connection.execute("CREATE TRIGGER reject_insert BEFORE INSERT ON archive_messages BEGIN SELECT RAISE(ABORT,'synthetic'); END")
    archive.connection.commit()
    with pytest.raises(sqlite3.IntegrityError):
        archive.poll()
    assert archive.connection.execute('SELECT COUNT(*) FROM cursors').fetchone()[0] == 0
    assert archive.connection.execute('SELECT COUNT(*) FROM seen').fetchone()[0] == 0
    archive.connection.execute('DROP TRIGGER reject_insert')
    archive.connection.commit()
    assert archive.poll() == 1
    archive.close()


def test_changed_owner_and_group_rejected(db, tmp_path):
    path = tmp_path / 'archive.sqlite'
    archive = GroupArchive(db, GROUP, path)
    db.owner = 'different-self'
    with pytest.raises(RuntimeError, match='binding'):
        archive.poll()
    archive.close()
    db.owner = 'synthetic-self'
    db.check_group = lambda group: None
    with pytest.raises(RuntimeError, match='binding'):
        GroupArchive(db, 'another@chatroom', path)


def test_raw_binary_and_link_text_preserved(db, tmp_path):
    text = '<msg><appmsg><type>5</type><url>https://example.test/item</url></appmsg></msg>'
    db.add('a.db', 1, 1, text, local_type=49)
    archive = GroupArchive(db, GROUP, tmp_path / 'archive.sqlite')
    assert archive.poll() == 1
    row = archive.connection.execute('SELECT * FROM archive_messages').fetchone()
    assert row['content'] == text
    raw = json.loads(row['raw_json'])
    assert raw['metadata']['packed_info_data']['base64'] == 'cGFja2Vk'
    archive.close()


def test_real_converter_keeps_undecodable_original_bytes(db, tmp_path):
    original = b'\xff\xfe\x80\x81\x00\x00'
    db.add('a.db', 1, 1, original)
    db._msg_row_to_dict = lambda row, maps: FileOnlyDB._msg_row_to_dict(db, row, maps)
    archive = GroupArchive(db, GROUP, tmp_path / 'archive.sqlite')
    assert archive.poll() == 1
    row = archive.connection.execute('SELECT content,raw_json FROM archive_messages').fetchone()
    assert row['content'] != str(original)
    assert json.loads(row['raw_json'])['message_content'] == {'base64': base64.b64encode(original).decode()}
    archive.close()


def test_missing_material_never_reads_process_memory(tmp_path):
    account = tmp_path / 'account'
    (account / 'db_storage' / 'message').mkdir(parents=True)
    with patch.object(database, 'extract_master_key_from_cfg', side_effect=AssertionError('memory')), \
         patch.object(database.WeChatDB, 'extract_keys', side_effect=AssertionError('memory')):
        with pytest.raises(RuntimeError, match='keys'):
            FileOnlyDB(account, tmp_path / 'private', 'Synthetic')


def test_new_unkeyed_shard_pauses_without_extraction(tmp_path):
    reader = FileOnlyDB.__new__(FileOnlyDB)
    reader._keys = {}
    reader.master_key = None
    reader._db_files = []
    reader._collect_db_files = lambda: [('message/message_4.db', 'synthetic', 4096)]
    with patch.object(database.WeChatDB, 'extract_keys', side_effect=AssertionError('memory')):
        with pytest.raises(RuntimeError, match='keys'):
            reader._refresh_db_files()


def test_new_shard_can_derive_from_saved_master_without_memory(tmp_path):
    reader = FileOnlyDB.__new__(FileOnlyDB)
    reader.keys_file = str(tmp_path / 'keys.dpapi')
    reader._keys = {}
    reader.master_key = 'synthetic-master'
    reader._collect_db_files = lambda: [('message/message_4.db', 'synthetic', 4096)]
    reader._key_works = lambda rel: rel in reader._keys
    reader.derive_keys_from_master = lambda master: {'message/message_4.db': b'x' * 32}
    with patch.object(database.WeChatDB, 'extract_keys', side_effect=AssertionError('memory')):
        reader._refresh_db_files()
    assert reader._load_key_cache(reader.keys_file) == {'message/message_4.db': b'x' * 32}


def test_state_rejects_other_account_path(db, tmp_path):
    path = tmp_path / 'archive.sqlite'
    archive = GroupArchive(db, GROUP, path)
    archive.close()
    db.account_dir = str(tmp_path / 'other-account')
    with pytest.raises(ValueError, match='another account'):
        GroupArchive(db, GROUP, path)


def test_output_inside_wechat_account_rejected(tmp_path):
    with pytest.raises(ValueError, match='outside'):
        FileOnlyDB(tmp_path, tmp_path / 'cache', 'Synthetic')


def snapshot_reader(tmp_path, *, applied=0):
    reader = FileOnlyDB.__new__(FileOnlyDB)
    reader.workdir = str(tmp_path / 'cache')
    Path(reader.workdir).mkdir()
    source = tmp_path / 'message_0.db'
    source.write_bytes(b'synthetic')
    reader._db_path = lambda rel: str(source)
    reader._key_works = lambda rel: True
    reader._keys = {'message_0.db': b'x' * 32}
    stamp = Path(reader.workdir) / 'message_0.db.stamp'
    def parent_open(self, rel):
        stat = source.stat()
        stamp.write_text(f'{database.STAMP_VERSION},{stat.st_mtime!r},{stat.st_size},0.0,0,{applied}')
        return sqlite3.connect(':memory:')
    return reader, source, parent_open


def test_incomplete_wal_does_not_supply_rows(tmp_path):
    reader, source, parent_open = snapshot_reader(tmp_path, applied=-1)
    with patch.object(database.WeChatDB, '_open', parent_open):
        with pytest.raises(RuntimeError, match='snapshot'):
            reader._open('message_0.db')


def test_source_changes_during_snapshot_pause(tmp_path):
    reader, source, parent_open = snapshot_reader(tmp_path)
    def changed(self, rel):
        conn = parent_open(self, rel)
        source.write_bytes(b'changed-size')
        return conn
    with patch.object(database.WeChatDB, '_open', changed):
        with pytest.raises(RuntimeError, match='snapshot'):
            reader._open('message_0.db')


def wal_checksum(data, state=(0, 0)):
    a, b = state
    for x, y in struct.iter_unpack('<II', data):
        a = (a + x + b) & 0xffffffff
        b = (b + y + a) & 0xffffffff
    return a, b


def test_wal_applies_overflow_pages_only_through_last_commit(tmp_path):
    target = tmp_path / 'snapshot.db'
    initial = bytearray(8192)
    initial[:16] = b'SQLite format 3\0'
    initial[28:32] = struct.pack('>I', 2)
    target.write_bytes(initial)
    header = struct.pack('>IIIIII', 0x377f0682, 3007000, 4096, 0, 9, 10)
    state = wal_checksum(header)
    wal = header + struct.pack('>II', *state)
    for commit, content in [(2, b'B' * 4096), (0, b'C' * 4096)]:
        head = struct.pack('>IIII', 2, commit, 9, 10)
        state = wal_checksum(head[:8] + content, state)
        wal += head + struct.pack('>II', *state) + content
    path = tmp_path / 'source.db-wal'
    path.write_bytes(wal)
    reader = FileOnlyDB.__new__(FileOnlyDB)
    with patch('qq_relay.wechat_native.archive._decrypt_page', side_effect=lambda key, page, pgno: page):
        reader._merge_wal(str(target), str(path), b'x' * 32, 0)
    assert target.read_bytes()[4096:] == b'B' * 4096
