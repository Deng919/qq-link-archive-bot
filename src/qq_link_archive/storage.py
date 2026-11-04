"""Small SQLite repository. Each write owns and commits its connection."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS links (
                    id INTEGER PRIMARY KEY, owner TEXT NOT NULL,
                    original_url TEXT NOT NULL, url TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'pending',
                    error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(owner,url)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY, owner TEXT NOT NULL, external_id TEXT NOT NULL,
                    note TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(owner,external_id)
                );
                CREATE TABLE IF NOT EXISTS sources (
                    link_id INTEGER NOT NULL REFERENCES links(id),
                    message_id INTEGER NOT NULL REFERENCES messages(id),
                    PRIMARY KEY(link_id,message_id)
                );
                CREATE TABLE IF NOT EXISTS allowed_users (openid TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS inbox (
                    id INTEGER PRIMARY KEY, owner TEXT NOT NULL, msg_id TEXT NOT NULL,
                    content TEXT NOT NULL, received_at REAL NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued', reply TEXT NOT NULL DEFAULT '',
                    reply_state TEXT NOT NULL DEFAULT 'pending', UNIQUE(owner,msg_id)
                );
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _item(db, row):
        if row is None:
            return None
        item = dict(row)
        item['tags'] = json.loads(item['tags'])
        item['notes'] = [r[0] for r in db.execute('''
            SELECT m.note FROM sources s JOIN messages m ON m.id=s.message_id
            WHERE s.link_id=? ORDER BY m.id
        ''', (item['id'],))]
        return item

    def save(self, owner, message_id, note, urls):
        with self.connect() as db:
            # Acquire the write lock before checking for redelivery.
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT id FROM messages WHERE owner=? AND external_id=?', (owner, message_id)).fetchone()
            if old:
                rows = db.execute('SELECT l.* FROM links l JOIN sources s ON l.id=s.link_id WHERE s.message_id=? ORDER BY l.id', (old['id'],)).fetchall()
                return [self._item(db, r) for r in rows], True
            mid = db.execute('INSERT INTO messages(owner,external_id,note) VALUES(?,?,?)', (owner, message_id, note)).lastrowid
            ids = []
            for original, canonical in urls:
                db.execute('INSERT OR IGNORE INTO links(owner,original_url,url) VALUES(?,?,?)', (owner, original, canonical))
                lid = db.execute('SELECT id FROM links WHERE owner=? AND url=?', (owner, canonical)).fetchone()[0]
                db.execute('INSERT OR IGNORE INTO sources VALUES(?,?)', (lid, mid))
                if lid not in ids:
                    ids.append(lid)
            return [self._item(db, db.execute('SELECT * FROM links WHERE id=?', (i,)).fetchone()) for i in ids], False

    def get(self, owner: str | None, item_id: int):
        with self.connect() as db:
            return self._item(db, db.execute('SELECT * FROM links WHERE id=? AND (? IS NULL OR owner=?)', (item_id, owner, owner)).fetchone())

    def list(self, owner: str | None = None, limit: int = 20):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM links WHERE (? IS NULL OR owner=?) ORDER BY id DESC LIMIT ?', (owner, owner, max(1, min(limit, 1000)))).fetchall()
            return [self._item(db, r) for r in rows]

    def search(self, owner: str | None, query: str, limit: int = 10):
        # Escape LIKE wildcards so a user query is a literal substring search.
        q = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        with self.connect() as db:
            rows = db.execute(r'''SELECT l.* FROM links l WHERE (? IS NULL OR l.owner=?) AND
                (l.title LIKE ? ESCAPE '\' OR l.url LIKE ? ESCAPE '\' OR l.summary LIKE ? ESCAPE '\'
                OR EXISTS(SELECT 1 FROM sources s JOIN messages m ON m.id=s.message_id
                WHERE s.link_id=l.id AND m.note LIKE ? ESCAPE '\')) ORDER BY l.id DESC LIMIT ?''',
                (owner, owner, q, q, q, q, max(1, min(limit, 1000)))).fetchall()
            return [self._item(db, r) for r in rows]

    def export(self, owner: str | None = None) -> str:
        with self.connect() as db:
            rows = db.execute('SELECT * FROM links WHERE (? IS NULL OR owner=?) ORDER BY id', (owner, owner))
            return ''.join(json.dumps(self._item(db, r), ensure_ascii=False) + '\n' for r in rows)

    def pending(self, owner=None, limit=5):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM links WHERE status='pending' AND (? IS NULL OR owner=?) ORDER BY id LIMIT ?", (owner, owner, limit))]

    def update(self, item_id, *, title='', summary='', tags=(), status='complete', error=''):
        with self.connect() as db:
            db.execute('UPDATE links SET title=?,summary=?,tags=?,status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?', (title, summary, json.dumps(list(tags), ensure_ascii=False), status, error, item_id))

    def retry(self, owner=None):
        with self.connect() as db:
            return db.execute("UPDATE links SET status='pending',error='' WHERE status='failed' AND (? IS NULL OR owner=?)", (owner, owner)).rowcount

    def is_allowed(self, owner):
        with self.connect() as db:
            return db.execute('SELECT 1 FROM allowed_users WHERE openid=?', (owner,)).fetchone() is not None

    def allow(self, owner):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO allowed_users VALUES(?)', (owner,))

    def recover_inbox(self):
        with self.connect() as db:
            return db.execute("UPDATE inbox SET state='queued' WHERE state IN ('working','failed')").rowcount

    def enqueue(self, owner, msg_id, content, received_at):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM inbox WHERE owner=? AND msg_id=?', (owner, msg_id)).fetchone():
                return False
            if db.execute("SELECT count(*) FROM inbox WHERE state IN ('queued','working')").fetchone()[0] >= 200:
                raise OverflowError('归档消息积压，稍后恢复连接')
            db.execute('INSERT INTO inbox(owner,msg_id,content,received_at) VALUES(?,?,?,?)', (owner, msg_id, content, received_at))
            return True

    def claim_inbox(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT * FROM inbox WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE inbox SET state='working' WHERE id=?", (row['id'],))
            return dict(row) if row else None

    def prepare_reply(self, row_id, reply):
        with self.connect() as db:
            db.execute('UPDATE inbox SET reply=? WHERE id=?', (reply, row_id))

    def finish_inbox(self, row_id, state, reply_state):
        with self.connect() as db:
            db.execute('UPDATE inbox SET state=?,reply_state=? WHERE id=?', (state, reply_state, row_id))
