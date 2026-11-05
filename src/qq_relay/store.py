"""Durable transport records. Callers, rather than this service, own read cursors."""
from contextlib import contextmanager
import json
from pathlib import Path
import time
import uuid


class RelayError(ValueError):
    def __init__(self, code, status=400, **details):
        super().__init__(code)
        self.code, self.status, self.details = code, status, details


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


class Store:
    def __init__(self, path, *, event_bytes=128*1024*1024, file_quota=1024**3, retention_days=7):
        import sqlite3
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.event_bytes, self.file_quota, self.retention = event_bytes, file_quota, retention_days*86400
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS allowed_users(owner TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup TEXT UNIQUE NOT NULL, payload TEXT NOT NULL, size INTEGER NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS outgoing(id TEXT PRIMARY KEY, ikey TEXT UNIQUE NOT NULL,
                    body TEXT NOT NULL, target TEXT NOT NULL, reply_id TEXT NOT NULL, seq INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued', result TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL,
                    size INTEGER NOT NULL, url TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
                    error TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
            ''')

    @contextmanager
    def connect(self):
        import sqlite3
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _get(db, key, default=None):
        row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def _set(db, key, value):
        db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key, encode(value)))

    def checkpoint(self):
        with self.connect() as db:
            return tuple(self._get(db, 'checkpoint', [None, None]))

    def ready(self, session_id, sequence):
        with self.connect() as db:
            self._set(db, 'checkpoint', [session_id, sequence])

    def reset_checkpoint(self):
        with self.connect() as db:
            self._set(db, 'checkpoint', [None, None])
            self._set(db, 'recovery_gap', True)

    def ingest(self, account, event, session_id, sequence):
        d = event['d']
        ext = d.get('message_scene', {}).get('ext', [])
        idx = next((v for v in ext if isinstance(v, str) and v.startswith('msg_idx=')), '')
        owner = d['author']['user_openid']
        identity = encode([account, owner, d['id'], idx])
        payload = encode({'platform': 'qq', 'account': account, 'scene': 'c2c',
            'sender': owner, 'message_id': d['id'], 'timestamp': d.get('timestamp'),
            'content': d.get('content', ''), 'attachments': d.get('attachments', []),
            'raw': event})
        size = len(payload.encode('utf-8'))
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT id FROM events WHERE dedup=?', (identity,)).fetchone():
                self._set(db, 'checkpoint', [session_id, sequence])
                return None
            total = db.execute('SELECT COALESCE(sum(size),0) FROM events').fetchone()[0]
            if total + size > self.event_bytes:
                raise RelayError('event_capacity_exceeded', 507)
            eid = db.execute('INSERT INTO events(dedup,payload,size,created) VALUES(?,?,?,?)',
                             (identity, payload, size, time.time())).lastrowid
            self._set(db, 'checkpoint', [session_id, sequence])
            return eid

    def events(self, after=0, limit=100):
        with self.connect() as db:
            floor = self._get(db, 'floor', 0)
            if after < floor:
                raise RelayError('cursor_expired', 410, oldest_cursor=floor)
            last = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
            last = last[0] if last else floor
            if after > last:
                raise RelayError('cursor_ahead', 400, latest_cursor=last)
            rows = db.execute('SELECT id,payload FROM events WHERE id>? ORDER BY id LIMIT ?',
                              (after, max(1, min(limit, 100)))).fetchall()
            items = [dict(json.loads(r['payload']), event_id=r['id']) for r in rows]
            return {'events': items, 'next_cursor': items[-1]['event_id'] if items else after}

    def event(self, event_id):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM events WHERE id=?', (event_id,)).fetchone()
            if not row:
                raise RelayError('event_not_found', 404)
            return dict(json.loads(row[0]), event_id=event_id)

    def allow(self, owner):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO allowed_users VALUES(?)', (owner,))

    def is_allowed(self, owner):
        with self.connect() as db:
            return db.execute('SELECT 1 FROM allowed_users WHERE owner=?', (owner,)).fetchone() is not None

    @staticmethod
    def _message(row):
        if not row:
            raise RelayError('request_not_found', 404)
        return {'request_id': row['id'], 'state': row['state'], 'body': json.loads(row['body']),
                'target': row['target'], 'reply_id': row['reply_id'], 'msg_seq': row['seq'],
                'result': json.loads(row['result']), 'error': row['error'], 'created': row['created']}

    def enqueue_message(self, key, body, target, reply_id):
        text = encode(body)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM outgoing WHERE ikey=?', (key,)).fetchone()
            if old:
                if (old['body'], old['target'], old['reply_id']) != (text, target, reply_id):
                    raise RelayError('idempotency_conflict', 409)
                return self._message(old)
            if db.execute("SELECT count(*) FROM outgoing WHERE state IN ('queued','sending')").fetchone()[0] >= 200:
                raise RelayError('send_queue_full', 503)
            seq = 0
            if reply_id:
                seq = db.execute('SELECT COALESCE(max(seq),0)+1 FROM outgoing WHERE target=? AND reply_id=?',
                                 (target, reply_id)).fetchone()[0]
            rid = uuid.uuid4().hex
            db.execute('INSERT INTO outgoing(id,ikey,body,target,reply_id,seq,created) VALUES(?,?,?,?,?,?,?)',
                       (rid, key, text, target, reply_id, seq, time.time()))
            return self._message(db.execute('SELECT * FROM outgoing WHERE id=?', (rid,)).fetchone())

    def message(self, request_id):
        with self.connect() as db:
            return self._message(db.execute('SELECT * FROM outgoing WHERE id=?', (request_id,)).fetchone())

    def claim_message(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT * FROM outgoing WHERE state='queued' ORDER BY created,id LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE outgoing SET state='sending' WHERE id=?", (row['id'],))
                return self._message(row)

    def finish_message(self, rid, state, result=None, error=''):
        with self.connect() as db:
            db.execute('UPDATE outgoing SET state=?,result=?,error=? WHERE id=?', (state, encode(result or {}), error, rid))

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE outgoing SET state='unknown',error='interrupted_send' WHERE state='sending'")
            db.execute("UPDATE files SET state='failed',error='interrupted_transfer' WHERE state='uploading'")

    @staticmethod
    def _file(row):
        if not row:
            raise RelayError('file_not_found', 404)
        return {'file_id': row['id'], 'filename': row['name'], 'content_type': row['mime'],
                'size': row['size'], 'state': row['state'], 'url': row['url'],
                'error': row['error'], 'created': row['created']}

    def add_file(self, name, size, mime, *, url='', state='pending'):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            total = db.execute("SELECT COALESCE(sum(size),0) FROM files WHERE state IN ('pending','uploading','ready')").fetchone()[0]
            if size < 0 or total + size > self.file_quota:
                raise RelayError('file_quota_exceeded', 507)
            fid = uuid.uuid4().hex
            db.execute('INSERT INTO files(id,name,mime,size,url,state,created) VALUES(?,?,?,?,?,?,?)',
                       (fid, name[:256], mime[:128], size, url, state, time.time()))
            return self._file(db.execute('SELECT * FROM files WHERE id=?', (fid,)).fetchone())

    def file(self, fid):
        with self.connect() as db:
            return self._file(db.execute('SELECT * FROM files WHERE id=?', (fid,)).fetchone())

    def finish_file(self, fid, state, *, size=None, error=''):
        with self.connect() as db:
            db.execute('UPDATE files SET state=?,size=COALESCE(?,size),error=? WHERE id=?', (state, size, error, fid))

    def pending_files(self):
        with self.connect() as db:
            return [self._file(r) for r in db.execute("SELECT * FROM files WHERE state='pending' ORDER BY created LIMIT 1")]

    def cleanup(self, now=None):
        cutoff = (time.time() if now is None else now) - self.retention
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            floor = db.execute('SELECT max(id) FROM events WHERE created<?', (cutoff,)).fetchone()[0]
            if floor is not None:
                db.execute('DELETE FROM events WHERE id<=?', (floor,))
                self._set(db, 'floor', max(floor, self._get(db, 'floor', 0)))
            files = [r[0] for r in db.execute("SELECT id FROM files WHERE created<? AND state!='expired'", (cutoff,))]
            db.execute("UPDATE files SET state='expired',url='' WHERE created<?", (cutoff,))
            db.execute("DELETE FROM outgoing WHERE created<? AND state NOT IN ('queued','sending')", (cutoff,))
            return files

    def status(self):
        with self.connect() as db:
            last = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
            return {'latest_cursor': last[0] if last else 0, 'oldest_cursor': self._get(db, 'floor', 0),
                    'recovery_gap': self._get(db, 'recovery_gap', False),
                    'queued_messages': db.execute("SELECT count(*) FROM outgoing WHERE state='queued'").fetchone()[0]}
