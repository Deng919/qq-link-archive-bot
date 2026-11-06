"""Chat-specific state; never opens the transport database."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from .commands import CHAT_IDLE_SECONDS,chat_text,is_business,select_chat


def conversation(event):
    # Preserve opt-in chat history separately from old unrestricted AI history.
    identity=['explicit-chat-v1',event['account'],event['scene'],event['sender']]
    return hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()


class ChatState:
    def __init__(self,path):
        self.path=Path(path).resolve(); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(eid INTEGER PRIMARY KEY, event TEXT NOT NULL,
                    conversation TEXT NOT NULL, body TEXT, ikey TEXT NOT NULL, request_id TEXT,
                    state TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS turns(eid INTEGER PRIMARY KEY,conversation TEXT NOT NULL,
                    user TEXT NOT NULL,assistant TEXT NOT NULL,created REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS turns_conversation ON turns(conversation,eid);
            ''')

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=3); db.row_factory=sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    @staticmethod
    def _get(db,key):
        row=db.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _set(db,key,value):
        db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,json.dumps(value)))

    @property
    def cursor(self):
        with self.connect() as db: return self._get(db,'cursor')

    def _active_modes(self,db):
        now=time.time()
        return {key:expiry for key,expiry in (self._get(db,'chat_modes') or {}).items()
                if type(expiry) in (int,float) and expiry>now}

    def initialize(self,source,latest,stream_id=None):
        source=source.rstrip('/')
        with self.connect() as db:
            old=self._get(db,'source')
            if old is not None and old!=source: raise ValueError('中转地址已改变，请为新来源选择独立聊天数据目录')
            old_stream=self._get(db,'stream_id')
            if old is not None and old_stream!=stream_id:
                raise ValueError('中转数据来源已改变，请使用独立聊天数据目录，避免回复错人')
            self._set(db,'source',source)
            self._set(db,'stream_id',stream_id)
            if self._get(db,'cursor') is None: self._set(db,'cursor',latest)

    def advance_gap(self,cursor):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM jobs WHERE state='pending'").fetchone():
                raise ValueError('存在待确认回复，不能跳过读取位置')
            self._set(db,'cursor',cursor)

    def prepare(self,event):
        if any(not isinstance(event.get(k),str) or not event[k] for k in ('account','scene','sender')):
            raise ValueError('中转事件身份字段无效')
        minimal={k:event.get(k) for k in ('event_id','account','scene','sender','content','timestamp','received_at')}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            account=self._get(db,'account')
            if account and account!=event['account']: raise ValueError('机器人账户已改变，请使用独立聊天数据目录')
            self._set(db,'account',event['account'])
            if db.execute("SELECT 1 FROM jobs WHERE state='pending' AND eid!=?",(event['event_id'],)).fetchone():
                raise ValueError('先完成当前待处理消息')
            modes=self._active_modes(db)
            if modes!=(self._get(db,'chat_modes') or {}): self._set(db,'chat_modes',modes)
            enabled=conversation(event) in modes
            selected,mode=select_chat(event,enabled)
            session=bool(selected and selected.strip()) and (mode is True or (enabled and chat_text(event.get('content')) is None))
            minimal.update(chat_input=selected,chat_mode=mode,chat_session=session,
                           chat_silent=mode is False and is_business(event),
                           chat_receipt=event.get('scene')=='c2c' and not (selected and selected.strip())
                               and (mode is None or is_business(event)))
            db.execute('INSERT OR IGNORE INTO jobs(eid,event,conversation,ikey,created) VALUES(?,?,?,?,?)',
                       (event['event_id'],json.dumps(minimal,ensure_ascii=False),conversation(event),
                        'cockpit-chat-'+hashlib.sha256(json.dumps([event['account'],event['event_id']]).encode()).hexdigest(),time.time()))

    def pending(self):
        with self.connect() as db:
            row=db.execute("SELECT * FROM jobs WHERE state='pending' ORDER BY eid LIMIT 1").fetchone()
            if not row: return None
            value=dict(row); value['event']=json.loads(value['event']); value['body']=json.loads(value['body']) if value['body'] else None
            value['key']=value.pop('ikey')
            return value

    def set_answer(self,eid,answer):
        with self.connect() as db:
            value={'type':'text','reply_to':eid,'content':answer}
            stream_id=self._get(db,'stream_id')
            if stream_id: value['stream_id']=stream_id
            body=json.dumps(value,ensure_ascii=False)
            db.execute('UPDATE jobs SET body=? WHERE eid=? AND body IS NULL',(body,eid))

    def set_request(self,eid,request_id):
        with self.connect() as db: db.execute('UPDATE jobs SET request_id=? WHERE eid=?',(request_id,eid))

    def finish(self,eid,state,error=''):
        if state not in ('sent','failed','skipped','unknown'): raise ValueError('无效聊天处理状态')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM jobs WHERE eid=? AND state='pending'",(eid,)).fetchone()
            if not row: return
            event=json.loads(row['event'])
            business=event.get('chat_silent') or is_business(event)
            mode=False if business else event.get('chat_mode')
            # A late close still returns to relay; a late open never enables AI.
            # Complete the switch and cursor atomically after the notice outcome.
            if mode is False or (row['body'] and state=='sent' and (mode is True or event.get('chat_session'))):
                modes=self._active_modes(db)
                if mode is False: modes.pop(row['conversation'],None)
                else:
                    now=time.time(); received=event.get('received_at')
                    expiry=(min(now,received) if type(received) in (int,float) else now)+CHAT_IDLE_SECONDS
                    if expiry>now: modes[row['conversation']]=expiry
                    else: modes.pop(row['conversation'],None)
                self._set(db,'chat_modes',modes)
            if state=='sent':
                body=json.loads(row['body'])
                text=event.get('chat_input',chat_text(event.get('content')))
                if text and text.strip() and not business:
                    db.execute('INSERT OR IGNORE INTO turns VALUES(?,?,?,?,?)',
                               (eid,row['conversation'],text,body['content'],time.time()))
                    db.execute('DELETE FROM turns WHERE conversation=? AND eid NOT IN (SELECT eid FROM turns WHERE conversation=? ORDER BY eid DESC LIMIT 10)',
                               (row['conversation'],row['conversation']))
            db.execute('UPDATE jobs SET state=?,error=? WHERE eid=?',(state,error,eid))
            self._set(db,'cursor',eid)
            # Retain at most 100 conversations and 2000 terminal records.
            db.execute('DELETE FROM turns WHERE conversation NOT IN (SELECT conversation FROM turns GROUP BY conversation ORDER BY max(eid) DESC LIMIT 100)')
            db.execute("DELETE FROM jobs WHERE state!='pending' AND eid NOT IN (SELECT eid FROM jobs WHERE state!='pending' ORDER BY eid DESC LIMIT 2000)")

    def history(self,event):
        with self.connect() as db:
            rows=db.execute('SELECT user,assistant FROM turns WHERE conversation=? ORDER BY eid DESC LIMIT 10',(conversation(event),)).fetchall()
        selected=[]; size=0
        for row in rows:
            if is_business({'content':row['user']}): continue
            length=len(row['user'])+len(row['assistant'])
            if size+length>24000: break
            selected.append(row); size+=length
        return [message for row in reversed(selected) for message in (
            {'role':'user','content':row['user']},{'role':'assistant','content':row['assistant']})]

    def stats(self):
        with self.connect() as db:
            return dict(db.execute('SELECT state,count(*) FROM jobs GROUP BY state').fetchall(),
                        chat_modes=len(self._active_modes(db)))
