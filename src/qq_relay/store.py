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
    def __init__(self, path, *, event_bytes=128*1024*1024, file_quota=1024**3, retention_days=7, file_limit=200*1024*1024):
        import sqlite3
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.event_bytes, self.file_quota, self.retention = event_bytes, file_quota, retention_days*86400
        self.file_limit = file_limit
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS allowed_users(owner TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup TEXT UNIQUE NOT NULL, payload TEXT NOT NULL, size INTEGER NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS outgoing(id TEXT PRIMARY KEY, ikey TEXT UNIQUE NOT NULL,
                    body TEXT NOT NULL, target TEXT NOT NULL, platform TEXT NOT NULL DEFAULT 'qq',
                    reply_id TEXT NOT NULL, seq INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued', result TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '', created REAL NOT NULL, expires REAL NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL,
                    size INTEGER NOT NULL, url TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
                    error TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
            ''')
            if 'expires' not in [r[1] for r in db.execute('PRAGMA table_info(outgoing)')]:
                db.execute('ALTER TABLE outgoing ADD COLUMN expires REAL NOT NULL DEFAULT 0')
            if 'platform' not in [r[1] for r in db.execute('PRAGMA table_info(outgoing)')]:
                db.execute("ALTER TABLE outgoing ADD COLUMN platform TEXT NOT NULL DEFAULT 'qq'")
            if 'source' not in [r[1] for r in db.execute('PRAGMA table_info(allowed_users)')]:
                db.execute("ALTER TABLE allowed_users ADD COLUMN source TEXT NOT NULL DEFAULT 'paired'")
            db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',('stream_id',encode(uuid.uuid4().hex)))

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

    def channel_cursor(self, channel):
        with self.connect() as db:
            return self._get(db, 'cursor:'+channel, 0)

    def set_channel_cursor(self, channel, cursor):
        if not isinstance(channel, str) or not isinstance(cursor, int) or cursor < 0:
            raise RelayError('invalid_channel_cursor')
        with self.connect() as db:
            self._set(db, 'cursor:'+channel, cursor)

    def ingest_channel_batch(self, channel, stream_id, events, cursor):
        """Commit the adapter source binding, events and cursor together."""
        if not isinstance(stream_id, str) or not stream_id or type(cursor) is not int or cursor < 0:
            raise RelayError('invalid_channel_cursor')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = self._get(db, 'stream:'+channel)
            if old and old != stream_id:
                raise RelayError('channel_stream_changed', 409)
            if cursor < self._get(db, 'cursor:'+channel, 0):
                raise RelayError('invalid_channel_cursor')
            for event in events:
                if event.get('platform') != channel:
                    raise RelayError('invalid_normalized_event')
                self.ingest_normalized(event, connection=db)
            self._set(db, 'stream:'+channel, stream_id)
            self._set(db, 'cursor:'+channel, cursor)

    def check_account(self, account):
        if not account: return
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = self._get(db, 'account')
            if old is None:
                row = db.execute('SELECT payload FROM events LIMIT 1').fetchone()
                old = json.loads(row[0]).get('account') if row else None
            if old and old != account: raise RelayError('account_data_conflict', 409)
            self._set(db, 'account', account)

    def ready(self, session_id, sequence):
        with self.connect() as db:
            self._set(db, 'checkpoint', [session_id, sequence])

    def reset_checkpoint(self):
        with self.connect() as db:
            self._set(db, 'checkpoint', [None, None])
            self._set(db, 'recovery_gap', True)

    def ingest(self, account, event, session_id, sequence):
        d = event['d']
        scene = d.get('message_scene')
        ext = scene.get('ext', []) if isinstance(scene, dict) else []
        if not isinstance(ext, list): ext = []
        idx = next((v for v in ext if isinstance(v, str) and v.startswith('msg_idx=')), '')
        owner = d['author']['user_openid']
        identity = encode([account, owner, d['id'], idx])
        attachments = d.get('attachments')
        attachments = attachments if isinstance(attachments, list) else []
        now = time.time()
        value = {'platform': 'qq', 'account': account, 'scene': 'c2c',
            'sender': owner, 'message_id': d['id'], 'timestamp': d.get('timestamp'),
            'received_at': now, 'content': d.get('content', ''), 'attachments': [], 'raw': event}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT id FROM events WHERE dedup=?', (identity,)).fetchone():
                self._set(db, 'checkpoint', [session_id, sequence])
                return None
            for item in attachments:
                if not isinstance(item, dict):
                    value['attachments'].append(item)
                    continue
                item = dict(item)
                url = item.get('url')
                if isinstance(url, str) and url:
                    if db.execute('SELECT count(*) FROM files').fetchone()[0] >= 2000:
                        item['transfer_error'] = 'file_records_full'
                        value['attachments'].append(item)
                        continue
                    size = item.get('size')
                    size = size if type(size) is int and size > 0 else self.file_limit
                    total_files = db.execute("SELECT COALESCE(sum(size),0) FROM files WHERE state IN ('pending','downloading','uploading','ready','expired')").fetchone()[0]
                    error = 'file_too_large' if size > self.file_limit else ('file_quota_exceeded' if total_files + size > self.file_quota else '')
                    fid = uuid.uuid4().hex
                    db.execute('INSERT INTO files(id,name,mime,size,url,state,error,created) VALUES(?,?,?,?,?,?,?,?)',
                        (fid, str(item.get('filename', 'attachment'))[:256], str(item.get('content_type', 'application/octet-stream'))[:128],
                         size, url, 'failed' if error else 'pending', error, now))
                    item['file_id'] = fid
                value['attachments'].append(item)
            payload = encode(value)
            size = len(payload.encode('utf-8'))
            total = db.execute('SELECT COALESCE(sum(size),0) FROM events').fetchone()[0]
            if total + size > self.event_bytes:
                raise RelayError('event_capacity_exceeded', 507)
            eid = db.execute('INSERT INTO events(dedup,payload,size,created) VALUES(?,?,?,?)',
                             (identity, payload, size, time.time())).lastrowid
            self._set(db, 'checkpoint', [session_id, sequence])
            return eid

    def ingest_normalized(self, event, *, connection=None):
        """Persist an event already normalized by a non-QQ channel adapter."""
        if not isinstance(event, dict):
            raise RelayError('invalid_normalized_event')
        required = ('platform', 'account', 'scene', 'sender', 'message_id',
                    'received_at', 'content', 'attachments', 'raw')
        if any(key not in event for key in required):
            raise RelayError('invalid_normalized_event')
        platform = event['platform']
        if platform not in ('qq', 'wechat', 'qq_personal') or event['scene'] != 'c2c':
            raise RelayError('invalid_normalized_event')
        if any(not isinstance(event[key], str) or not event[key]
               for key in ('account', 'sender', 'message_id')):
            raise RelayError('invalid_normalized_event')
        import math
        if type(event['received_at']) not in (int, float) or not math.isfinite(event['received_at']):
            raise RelayError('invalid_normalized_event')
        if not isinstance(event['content'], str) or not isinstance(event['attachments'], list):
            raise RelayError('invalid_normalized_event')
        if not isinstance(event['raw'], dict):
            raise RelayError('invalid_normalized_event')
        payload = {k:v for k,v in event.items() if k != 'event_id'}
        identity = encode([platform, event['account'], event['scene'],
                           event['sender'], event['message_id']])
        encoded = encode(payload)
        size = len(encoded.encode('utf-8'))
        from contextlib import nullcontext
        with self.connect() if connection is None else nullcontext(connection) as db:
            if connection is None: db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT id FROM events WHERE dedup=?', (identity,)).fetchone():
                return None
            total = db.execute('SELECT COALESCE(sum(size),0) FROM events').fetchone()[0]
            if total + size > self.event_bytes:
                raise RelayError('event_capacity_exceeded', 507)
            return db.execute(
                'INSERT INTO events(dedup,payload,size,created) VALUES(?,?,?,?)',
                (identity, encoded, size, time.time())).lastrowid

    def events(self, after=0, limit=100):
        with self.connect() as db:
            # The watermark and rows must describe the same retention snapshot.
            db.execute('BEGIN')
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
            db.execute("INSERT OR REPLACE INTO allowed_users(owner,source) VALUES(?,'paired')", (owner,))

    def set_configured_allowed(self, owners):
        with self.connect() as db:
            db.execute("DELETE FROM allowed_users WHERE source='configured'")
            db.executemany("INSERT OR IGNORE INTO allowed_users(owner,source) VALUES(?,'configured')", [(o,) for o in owners])

    def is_allowed(self, owner):
        with self.connect() as db:
            return db.execute('SELECT 1 FROM allowed_users WHERE owner=?', (owner,)).fetchone() is not None

    @staticmethod
    def _message(row):
        if not row:
            raise RelayError('request_not_found', 404)
        return {'request_id': row['id'], 'state': row['state'], 'body': json.loads(row['body']),
                'target': row['target'], 'platform': row['platform'], 'reply_id': row['reply_id'], 'msg_seq': row['seq'],
                'result': json.loads(row['result']), 'error': row['error'], 'created': row['created'], 'expires': row['expires']}

    def enqueue_message(self, key, body, target, reply_id, expires=0, *, platform='qq'):
        if platform not in ('qq', 'wechat', 'qq_personal'):
            raise RelayError('invalid_platform')
        text = encode(body)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM outgoing WHERE ikey=?', (key,)).fetchone()
            if old:
                if (old['body'], old['target'], old['reply_id'], old['platform']) != (text, target, reply_id, platform):
                    raise RelayError('idempotency_conflict', 409)
                return self._message(old)
            if db.execute("SELECT count(*) FROM outgoing WHERE state IN ('queued','sending')").fetchone()[0] >= 200:
                raise RelayError('send_queue_full', 503)
            if db.execute('SELECT count(*) FROM outgoing').fetchone()[0] >= 2000:
                raise RelayError('send_records_full', 507)
            seq = 0
            if reply_id:
                seq = db.execute('SELECT COALESCE(max(seq),0)+1 FROM outgoing WHERE target=? AND platform=? AND reply_id=?',
                                 (target, platform, reply_id)).fetchone()[0]
            rid = uuid.uuid4().hex
            db.execute('INSERT INTO outgoing(id,ikey,body,target,platform,reply_id,seq,created,expires) VALUES(?,?,?,?,?,?,?,?,?)',
                       (rid, key, text, target, platform, reply_id, seq, time.time(), expires))
            return self._message(db.execute('SELECT * FROM outgoing WHERE id=?', (rid,)).fetchone())

    def message(self, request_id):
        with self.connect() as db:
            return self._message(db.execute('SELECT * FROM outgoing WHERE id=?', (request_id,)).fetchone())

    def message_by_key(self, key, body):
        with self.connect() as db:
            row = db.execute('SELECT * FROM outgoing WHERE ikey=?', (key,)).fetchone()
            if row and row['body'] != encode(body):
                raise RelayError('idempotency_conflict', 409)
            return self._message(row) if row else None

    def claim_message(self, platform=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if platform is None:
                row = db.execute("SELECT * FROM outgoing WHERE state='queued' ORDER BY created,id LIMIT 1").fetchone()
            else:
                row = db.execute("SELECT * FROM outgoing WHERE state='queued' AND platform=? ORDER BY created,id LIMIT 1", (platform,)).fetchone()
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
            db.execute("UPDATE files SET state='pending' WHERE state='downloading'")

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
            if db.execute('SELECT count(*) FROM files').fetchone()[0] >= 2000:
                raise RelayError('file_records_full', 507)
            total = db.execute("SELECT COALESCE(sum(size),0) FROM files WHERE state IN ('pending','downloading','uploading','ready','expired')").fetchone()[0]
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
            db.execute("UPDATE files SET state=?,size=COALESCE(?,size),error=? WHERE id=? AND state!='expired'", (state, size, error, fid))

    def pending_files(self):
        with self.connect() as db:
            return [self._file(r) for r in db.execute("SELECT * FROM files WHERE state='pending' ORDER BY created LIMIT 1")]

    def claim_file(self, fid):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            claimed = db.execute("UPDATE files SET state='downloading' WHERE id=? AND state='pending'", (fid,)).rowcount
            if claimed:
                return self._file(db.execute('SELECT * FROM files WHERE id=?', (fid,)).fetchone())

    def cleanup(self, now=None):
        cutoff = (time.time() if now is None else now) - self.retention
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            floor = db.execute('SELECT max(id) FROM events WHERE created<?', (cutoff,)).fetchone()[0]
            if floor is not None:
                db.execute('DELETE FROM events WHERE id<=?', (floor,))
                self._set(db, 'floor', max(floor, self._get(db, 'floor', 0)))
            protected = {json.loads(r[0]).get('file_id') for r in db.execute("SELECT body FROM outgoing WHERE state IN ('queued','sending')")}
            files = [r[0] for r in db.execute("SELECT id FROM files WHERE created<? AND state NOT IN ('expired','downloading','uploading')", (cutoff,)) if r[0] not in protected]
            db.executemany("UPDATE files SET state='expired',url='' WHERE id=?", [(fid,) for fid in files])
            db.execute("DELETE FROM outgoing WHERE created<? AND state NOT IN ('queued','sending')", (cutoff,))
            # Expired rows remain retryable until their physical bytes are removed.
            return [r[0] for r in db.execute("SELECT id FROM files WHERE state='expired'")]

    def release_files(self, ids):
        with self.connect() as db:
            db.executemany("UPDATE files SET size=0 WHERE id=? AND state='expired'", [(fid,) for fid in ids])
            db.executemany("DELETE FROM files WHERE id=? AND state='expired' AND created<?", [(fid, time.time()-2*self.retention) for fid in ids])

    def status(self):
        with self.connect() as db:
            last = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
            return {'stream_id': self._get(db,'stream_id'),
                    'latest_cursor': last[0] if last else 0, 'oldest_cursor': self._get(db, 'floor', 0),
                    'recovery_gap': self._get(db, 'recovery_gap', False),
                    'queued_messages': db.execute("SELECT count(*) FROM outgoing WHERE state='queued'").fetchone()[0]}
