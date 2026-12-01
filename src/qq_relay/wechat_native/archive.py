"""Account-bound, file-only group archive, separate from automated chat.

Initialization materials are provisioned separately with explicit authorization.
This module never extracts process memory, injects code or sends messages.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import time

from .database import WeChatDB, _decrypt_page, _protect_key_cache, _unprotect_key_cache
from .receive import ReceiveAdapter

POLL_SECONDS = 60


def _outside(source, destination):
    if Path(source).resolve() in (Path(destination).resolve(), *Path(destination).resolve().parents):
        raise ValueError('archive output must be outside the WeChat account directory')


class FileOnlyDB(WeChatDB):
    """Use only explicit account files and pre-provisioned DPAPI materials."""

    def __init__(self, account_dir, directory, expected_nickname):
        account = Path(account_dir).resolve()
        self.directory = Path(directory).resolve()
        _outside(account, self.directory)
        self.expected_nickname = expected_nickname
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / 'decrypted').mkdir(exist_ok=True)
        super().__init__(db_dir=str(account.parent), account=account.name,
                         workdir=str(self.directory / 'decrypted'),
                         keys_file=str(self.directory / 'keys.dpapi'))
        if self.get_self_info().get('nick_name') != expected_nickname:
            raise RuntimeError('account_binding_changed')

    def _collect_db_files(self):
        return [item for item in super()._collect_db_files()
                if Path(item[1]).name == 'contact.db'
                or re.fullmatch(r'message_\d+\.db', Path(item[1]).name)]

    def _load_or_extract_keys(self, master_key=None):
        self._keys = self._load_key_cache(self.keys_file)
        self.master_key = None
        material = self.directory / 'master.dpapi'
        if material.exists():
            try:
                self.master_key = json.loads(_unprotect_key_cache(material.read_bytes()))['master']
            except (KeyError, ValueError, TypeError):
                raise RuntimeError('keys_unavailable') from None
        if not self._keys and not self.master_key:
            raise RuntimeError('keys_unavailable')
        self._refresh_db_files()

    def _refresh_db_files(self):
        self._db_files = self._collect_db_files()
        missing = [rel for rel, _, _ in self._db_files if not self._key_works(rel)]
        if missing and self.master_key:
            self._keys.update(self.derive_keys_from_master(self.master_key))
            missing = [rel for rel, _, _ in self._db_files if not self._key_works(rel)]
            if not missing:
                blob = _protect_key_cache(json.dumps({rel: key.hex() for rel, key in self._keys.items()}).encode())
                temporary = self.keys_file + '.tmp'
                Path(temporary).write_bytes(blob)
                os.replace(temporary, self.keys_file)
        if missing:
            raise RuntimeError('keys_unavailable')

    def extract_keys(self):
        raise RuntimeError('memory_read_disabled')

    extract_master_key = extract_keys
    _find_weixin_pids = extract_keys

    def _auto_diagnose_key_failure(self, rel):
        raise RuntimeError('keys_unavailable')

    def _try_other_accounts(self):
        return False

    def _select_account_by_keys(self, candidates):
        return False

    def _signature(self, rel):
        source = Path(self._db_path(rel))
        result = []
        for path in (source, Path(str(source) + '-wal')):
            try:
                stat = path.stat()
                result.append((stat.st_mtime_ns, stat.st_size))
            except FileNotFoundError:
                result.append(None)
        return tuple(result)

    def _merge_wal(self, dst, wal_path, key, from_frame):
        """Validate one WAL generation; apply all page kinds to the last commit.

        Overflow pages are not B-tree pages, so filtering by first byte loses
        message payloads. Uncommitted frames must not enter the read snapshot.
        The caller checks source timestamps again before exposing the snapshot.
        """
        def checksum(data, state, order):
            a, b = state
            for x, y in struct.iter_unpack(order + 'II', data):
                a = (a + x + b) & 0xffffffff
                b = (b + y + a) & 0xffffffff
            return a, b

        with open(wal_path, 'rb') as source:
            header = source.read(32)
            if len(header) != 32:
                raise RuntimeError('snapshot_incomplete')
            magic, _, page_size = struct.unpack('>III', header[:12])
            if magic not in (0x377f0682, 0x377f0683) or page_size != 4096:
                raise RuntimeError('snapshot_incomplete')
            order = '<' if magic == 0x377f0682 else '>'
            state = checksum(header[:24], (0, 0), order)
            if state != struct.unpack('>II', header[24:]):
                raise RuntimeError('snapshot_incomplete')
            last_commit, committed_pages, index = 0, 0, 0
            while frame := source.read(4120):
                if len(frame) != 4120 or frame[8:16] != header[16:24]:
                    break  # Unwritten tail from a previous checkpoint generation.
                page_number, database_pages = struct.unpack('>II', frame[:8])
                state = checksum(frame[:8] + frame[24:], state, order)
                if page_number == 0 or state != struct.unpack('>II', frame[16:24]):
                    raise RuntimeError('snapshot_incomplete')
                index += 1
                if database_pages:
                    last_commit, committed_pages = index, database_pages
            source.seek(32)
            with open(dst, 'r+b') as target:
                for _ in range(last_commit):
                    frame = source.read(4120)
                    if len(frame) != 4120 or frame[8:16] != header[16:24]:
                        raise RuntimeError('snapshot_incomplete')
                    page_number = struct.unpack('>I', frame[:4])[0]
                    plaintext = _decrypt_page(key, frame[24:], page_number)
                    if page_number == 1 and plaintext[:16] != b'SQLite format 3\0':
                        raise RuntimeError('snapshot_incomplete')
                    target.seek((page_number - 1) * 4096)
                    target.write(plaintext)
                if last_commit:
                    target.truncate(committed_pages * 4096)
        return last_commit

    def _open(self, rel):
        if not self._key_works(rel):
            raise RuntimeError('keys_unavailable')
        before = self._signature(rel)
        conn = super()._open(rel)
        try:
            after = self._signature(rel)
            stamp = Path(self.workdir) / (rel.replace(os.sep, '__') + '.stamp')
            parts = stamp.read_text().split(',')
            source = Path(self._db_path(rel)).stat()
            if before != after or int(parts[5]) < 0 or float(parts[1]) != source.st_mtime or int(parts[2]) != source.st_size:
                raise RuntimeError('snapshot_incomplete')
        except BaseException:
            conn.close()
            raise
        return conn

    def check_group(self, group_id):
        conn = self._contact_conn()
        if conn is None:
            raise RuntimeError('group_binding_changed')
        try:
            if not conn.execute('SELECT 1 FROM contact WHERE username=?', (group_id,)).fetchone():
                raise RuntimeError('group_binding_changed')
        finally:
            conn.close()

    def get_sender_names(self, senders):
        """Resolve only requested senders from this account's contact snapshot.

        One connection per batch, never one decryption/open per message.
        Group-specific aliases are not inferred from unverified member blobs.
        """
        senders = sorted({sender for sender in senders if sender})
        if not senders:
            return {}
        conn = self._contact_conn()
        if conn is None:
            raise RuntimeError('snapshot_incomplete')
        try:
            names = {}
            for offset in range(0, len(senders), 500):
                batch = senders[offset:offset + 500]
                placeholders = ','.join('?' for _ in batch)
                for sender, remark, nickname in conn.execute(
                        f'SELECT username,remark,nick_name FROM contact WHERE username IN ({placeholders})', batch):
                    name = next((value.strip() for value in (remark, nickname)
                                 if isinstance(value, str) and value.strip()), '')
                    if name:
                        names[sender] = name
            return names
        finally:
            conn.close()

    def _msg_row_to_dict(self, row, maps=None):
        result = WeChatDB._msg_row_to_dict(self, row, maps)
        # Normalization may replace undecodable data with a type placeholder.
        # Preserve the original before ReceiveAdapter commits its cursor.
        result['message_content'] = row['message_content']
        return result


def _json_default(value):
    if isinstance(value, bytes):
        return {'base64': base64.b64encode(value).decode('ascii')}
    raise TypeError('unsupported archive value')


class GroupArchive:
    """One group per archive; archive rows and receive cursors commit together."""

    def __init__(self, db, group_id, path):
        if not isinstance(group_id, str) or not group_id.endswith('@chatroom'):
            raise ValueError('group must be a WeChat chatroom')
        _outside(db.account_dir, path)
        self.db, self.group_id = db, group_id
        self.identity = db.get_self_info()
        if not self.identity.get('username'):
            raise RuntimeError('account_binding_changed')
        db.check_group(group_id)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.receiver = ReceiveAdapter(db, str(path))
        self.connection = self.receiver._state
        self.connection.row_factory = sqlite3.Row
        binding = hashlib.sha256(json.dumps([self.identity, group_id], sort_keys=True).encode()).hexdigest()
        try:
            with self.connection:
                self.connection.execute('CREATE TABLE IF NOT EXISTS archive_binding (id INTEGER PRIMARY KEY CHECK(id=1), sha256 TEXT NOT NULL)')
                row = self.connection.execute('SELECT sha256 FROM archive_binding WHERE id=1').fetchone()
                if row and row[0] != binding:
                    raise RuntimeError('archive_binding_changed')
                self.connection.execute('INSERT OR IGNORE INTO archive_binding VALUES (1,?)', (binding,))
                self.connection.execute('''CREATE TABLE IF NOT EXISTS archive_messages (
                    platform TEXT NOT NULL CHECK(platform='wechat'), group_id TEXT NOT NULL,
                    shard TEXT NOT NULL, local_id INTEGER NOT NULL, server_id TEXT NOT NULL,
                    sender_id TEXT NOT NULL, create_time INTEGER NOT NULL, sort_seq INTEGER NOT NULL,
                    message_type TEXT NOT NULL, content TEXT NOT NULL, raw_json TEXT NOT NULL,
                    collected_at TEXT NOT NULL, PRIMARY KEY(platform,group_id,shard,local_id))''')
                self.connection.execute('CREATE INDEX IF NOT EXISTS archive_time ON archive_messages(create_time)')
                self.connection.execute('''CREATE TABLE IF NOT EXISTS archive_sender_names (
                    group_id TEXT NOT NULL, sender_id TEXT NOT NULL, display_name TEXT NOT NULL,
                    PRIMARY KEY(group_id,sender_id))''')
        except BaseException:
            self.close()
            raise

    def poll(self, limit=500):
        if self.db.get_self_info() != self.identity:
            raise RuntimeError('account_binding_changed')
        def deliver(connection, rows):
            now = datetime.now(timezone.utc).isoformat()
            for row in rows:
                if row['username'] != self.group_id:
                    raise RuntimeError('group_binding_changed')
                connection.execute('INSERT INTO archive_messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', (
                    'wechat', self.group_id, row['shard'], row['local_id'], str(row.get('server_id') or ''),
                    row.get('sender_username') or '', row['create_time'], row['sort_seq'], row['type'],
                    row.get('content') or '', json.dumps(row, ensure_ascii=False, default=_json_default), now))
            # Include existing senders so an idle poll also refreshes old names.
            senders = [row[0] for row in connection.execute(
                "SELECT DISTINCT sender_id FROM archive_messages WHERE platform='wechat' AND group_id=? AND sender_id<>''",
                (self.group_id,))]
            names = self.db.get_sender_names(senders)
            connection.execute('DELETE FROM archive_sender_names WHERE group_id=?', (self.group_id,))
            connection.executemany('INSERT INTO archive_sender_names VALUES(?,?,?)',
                                   [(self.group_id, sender, name) for sender, name in names.items()])
        return len(self.receiver.poll(self.group_id, limit=limit, include_history=True, sink=deliver))

    def close(self):
        self.receiver.close()


@contextmanager
def _instance_lock(path):
    # Keep the reader independent of chat/service imports.
    import msvcrt
    with open(path, 'a+b') as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError('archive_already_running') from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _write_status(directory, **fields):
    path = directory / 'status.json'
    now = datetime.now(timezone.utc).isoformat()
    last_success = None
    if fields.get('state') in ('running', 'idle'):
        last_success = now
    else:
        try:
            previous = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(previous, dict):
                candidate = previous.get('last_success_at')
                if not candidate and previous.get('state') in ('running', 'idle'):
                    candidate = previous.get('updated_at')
                if isinstance(candidate, str) and datetime.fromisoformat(candidate).tzinfo is not None:
                    last_success = candidate
        except (OSError, ValueError):
            pass
    fields.update(updated_at=now, last_success_at=last_success, pid=os.getpid(), poll_seconds=POLL_SECONDS)
    temporary = directory / 'status.json.tmp'
    temporary.write_text(json.dumps(fields, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Local file-only WeChat group archive')
    parser.add_argument('--config', required=True)
    parser.add_argument('command', choices=('run', 'once', 'status', 'search'))
    parser.add_argument('--text', default='')
    parser.add_argument('--limit', type=int, default=20)
    args = parser.parse_args(argv)
    try:
        config = json.loads(Path(args.config).read_text(encoding='utf-8'))
        directory = Path(config['directory']).resolve()
        path = directory / 'archive.sqlite'
        if args.command == 'status':
            print((directory / 'status.json').read_text(encoding='utf-8'))
            return 0
        if args.command == 'search':
            with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute('SELECT create_time,message_type,content FROM archive_messages WHERE instr(content,?)>0 ORDER BY create_time DESC LIMIT ?',
                                    (args.text, max(1, min(args.limit, 1000)))).fetchall()
                print(json.dumps([dict(row) for row in rows], ensure_ascii=False))
            return 0
        _outside(config['account_dir'], directory)
        directory.mkdir(parents=True, exist_ok=True)
        with _instance_lock(directory / 'archive.run.lock'):
            archive = None
            try:
                db = FileOnlyDB(config['account_dir'], directory, config['expected_nickname'])
                archive = GroupArchive(db, config['group_id'], path)
                while True:
                    try:
                        count = archive.poll()
                        total, last_time = archive.connection.execute('SELECT COUNT(*), MAX(create_time) FROM archive_messages').fetchone()
                        _write_status(directory, state='running' if args.command == 'run' else 'idle',
                                      last_batch=count, total=total, latest_message_time=last_time,
                                      memory_reads=False, sends=False)
                        if args.command == 'once':
                            print(json.dumps({'added': count, 'total': total}))
                            return 0
                        if count < 500:
                            time.sleep(POLL_SECONDS)
                    except RuntimeError as exc:
                        if str(exc) != 'snapshot_incomplete':
                            raise
                        _write_status(directory, state='retrying', error='snapshot_incomplete', memory_reads=False, sends=False)
                        if args.command == 'once':
                            raise
                        time.sleep(POLL_SECONDS)
            except Exception as exc:
                allowed = {'keys_unavailable', 'account_binding_changed', 'group_binding_changed',
                           'archive_binding_changed', 'snapshot_incomplete', 'memory_read_disabled'}
                code = str(exc) if str(exc) in allowed else type(exc).__name__
                _write_status(directory, state='paused', error=code, memory_reads=False, sends=False)
                print(json.dumps({'state': 'paused', 'error': code}))
                return 1
            finally:
                if archive is not None:
                    archive.close()
    except Exception as exc:
        print(json.dumps({'state': 'stopped', 'error': type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
