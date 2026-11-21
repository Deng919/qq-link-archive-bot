"""Chat-specific state; never opens the transport database."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from .commands import chat_text,message_text,memory_action,image_prompt,chat_control
from .emotion import valid_memory
from .config import validate_identity_map


def conversation(event, identity_map=()):
    identity_map = validate_identity_map(identity_map)
    platform = event.get('platform', 'qq')
    logical = next((item['logical_user'] for item in identity_map
                    if all((platform if key == 'platform' else event.get(key)) == item[key]
                           for key in ('platform', 'account', 'scene', 'sender'))), None)
    anchor = next((item for item in identity_map
                   if item['logical_user'] == logical and item['platform'] == 'qq'), None) if logical else None
    if anchor:
        identity = ['purpose-chat-v1', anchor['account'], anchor['scene'], anchor['sender']]
    elif logical:
        identity = ['purpose-chat-v1', 'logical', logical]
    elif platform == 'qq':
        # QQ's historical byte representation must remain unchanged.
        identity = ['purpose-chat-v1', event['account'], event['scene'], event['sender']]
    else:
        identity = ['purpose-chat-v1', platform, event['account'], event['scene'], event['sender']]
    return hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()


class ChatState:
    def __init__(self,path, *, identity_map=()):
        self.identity_map=validate_identity_map(identity_map)
        self._mapping_ready=False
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
                CREATE TABLE IF NOT EXISTS emotions(conversation TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,updated REAL NOT NULL);
            ''')
            if 'memory_update' not in {row['name'] for row in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN memory_update TEXT')
            columns={row['name'] for row in db.execute('PRAGMA table_info(jobs)')}
            for name in ('media_file_id','media_filename','media_mime','media_path','media_started'):
                if name not in columns: db.execute('ALTER TABLE jobs ADD COLUMN '+name+' TEXT')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=validate_identity_map(self._get(db,'identity_map') or ())
            # Add explicit links only when every existing identity retains its
            # logical user and storage anchor. Never rename or merge old groups.
            for item in previous:
                if item not in self.identity_map or conversation(item,previous)!=conversation(item,self.identity_map):
                    raise ValueError('逻辑用户映射已改变，请使用独立聊天数据目录')
            if previous!=self.identity_map:
                for row in db.execute("SELECT event,conversation FROM jobs WHERE state='pending'"):
                    event=json.loads(row['event'])
                    if conversation(event,self.identity_map)!=row['conversation']:
                        raise ValueError('逻辑用户映射会改变待处理消息的记忆归属，请先完成原任务')
            sources=self._sources(db)
            for item in self.identity_map:
                if any(p==item['platform'] and a!=item['account'] for p,a in sources):
                    raise ValueError('机器人账户已改变，请使用独立聊天数据目录')
            self._set(db,'identity_map',self.identity_map)
        self._mapping_ready=True

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=3); db.row_factory=sqlite3.Row
        try:
            with db:
                if self._mapping_ready and self._get(db,'identity_map')!=list(self.identity_map):
                    raise ValueError('逻辑用户映射已改变，请重新启动聊天模块')
                yield db
        finally: db.close()

    @staticmethod
    def _get(db,key):
        row=db.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _set(db,key,value):
        db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,json.dumps(value)))

    def _sources(self,db):
        sources=self._get(db,'sources')
        if sources is None:
            old_account=self._get(db,'account')
            sources=[['qq',old_account]] if old_account else []
        return sources

    @property
    def cursor(self):
        with self.connect() as db: return self._get(db,'cursor')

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
        platform=event.get('platform','qq')
        if (platform not in ('qq','wechat','qq_personal')
                or any(not isinstance(event.get(k),str) or not event[k].strip() for k in ('account','scene','sender'))):
            raise ValueError('中转事件身份字段无效')
        minimal={k:event.get(k) for k in ('event_id','account','scene','sender','content','timestamp','received_at')}
        minimal['platform']=platform
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            source = [platform, event['account']]
            sources = self._sources(db)
            if (any(p==platform and a!=event['account'] for p,a in sources)
                    or any(item['platform']==platform and item['account']!=event['account'] for item in self.identity_map)):
                raise ValueError('机器人账户已改变，请使用独立聊天数据目录')
            if source not in sources: sources.append(source)
            self._set(db, 'sources', sources)
            if platform=='qq': self._set(db,'account',event['account'])
            if db.execute("SELECT 1 FROM jobs WHERE state='pending' AND eid!=?",(event['event_id'],)).fetchone():
                raise ValueError('先完成当前待处理消息')
            media=image_prompt(event)
            selected=media or message_text(event)
            explicit=chat_text(event.get('content'))
            minimal.update(chat_policy='purpose-v1',chat_input=selected,chat_media='image-v1' if media else None,
                           chat_control=chat_control(event),
                           chat_delivery='proactive-image-v1' if media else None,
                           chat_has_attachments=bool(event.get('attachments')),
                           chat_memory_action=memory_action(event),
                           chat_help=event.get('scene')=='c2c' and explicit is not None
                               and not explicit.strip() and not event.get('attachments'))
            db.execute('INSERT OR IGNORE INTO jobs(eid,event,conversation,ikey,created) VALUES(?,?,?,?,?)',
                       (event['event_id'],json.dumps(minimal,ensure_ascii=False),conversation(event, self.identity_map),
                        'cockpit-chat-'+hashlib.sha256(json.dumps([event['account'],event['event_id']]).encode()).hexdigest(),time.time()))

    def pending(self):
        with self.connect() as db:
            row=db.execute("SELECT * FROM jobs WHERE state='pending' ORDER BY eid LIMIT 1").fetchone()
            if not row: return None
            value=dict(row); value['event']=json.loads(value['event']); value['body']=json.loads(value['body']) if value['body'] else None
            value['key']=value.pop('ikey')
            return value

    def set_image_request(self,eid,prompt):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT event,body,request_id FROM jobs WHERE eid=?',(eid,)).fetchone()
            if not row or row['body'] is not None or row['request_id']:
                raise ValueError('image_action_already_fixed')
            event=json.loads(row['event'])
            if event.get('chat_has_attachments',True): raise ValueError('image_reference_unsupported')
            if event.get('chat_media')=='image-v1': return
            event.update(chat_input=prompt,chat_media='image-v1',chat_delivery='proactive-image-v1',
                         chat_image_accepted=True)
            db.execute('UPDATE jobs SET event=?,memory_update=NULL WHERE eid=?',(json.dumps(event,ensure_ascii=False),eid))

    def image_results(self,event):
        with self.connect() as db:
            rows=db.execute("SELECT state FROM jobs WHERE conversation=? AND state!='pending' "
                            "AND json_extract(event,'$.chat_media')='image-v1' ORDER BY eid DESC LIMIT 3",
                            (conversation(event, self.identity_map),)).fetchall()
            return [{'state':row['state']} for row in rows]

    def set_answer(self,eid,answer,memory=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT event,body FROM jobs WHERE eid=?',(eid,)).fetchone()
            if row and row['body'] is None:
                event=json.loads(row['event'])
                if event.get('chat_control') in ('open','close'):
                    self._set(db,self._chat_gate_key(event),event['chat_control']=='open')
            value={'type':'text','reply_to':eid,'content':answer}
            stream_id=self._get(db,'stream_id')
            if stream_id: value['stream_id']=stream_id
            body=json.dumps(value,ensure_ascii=False)
            db.execute('UPDATE jobs SET body=?,memory_update=? WHERE eid=? AND body IS NULL',
                       (body,valid_memory(memory),eid))

    @staticmethod
    def _chat_gate_key(event):
        identity=[event.get(key) for key in ('platform','account','scene','sender')]
        return 'manual_chat:'+hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def chat_enabled(self,event):
        if event.get('platform','qq') not in ('wechat','qq_personal'): return True
        with self.connect() as db:
            return self._get(db,self._chat_gate_key(event)) is True

    def close_chat(self,event):
        if event.get('chat_control')!='close':raise ValueError('无效关闭命令')
        with self.connect() as db:self._set(db,self._chat_gate_key(event),False)

    def set_file_answer(self,eid,file_id,filename='generated.png',content_type='image/png'):
        with self.connect() as db:
            row=db.execute('SELECT media_file_id,event FROM jobs WHERE eid=?',(eid,)).fetchone()
            file_id=row['media_file_id'] or file_id
            event=json.loads(row['event'])
            value={'type':'file','file_id':file_id}
            if event.get('chat_delivery')=='proactive-image-v1':
                value.update(mode='proactive',target=event['sender'])
                if event.get('platform') in ('wechat','qq_personal'): value['platform']=event['platform']
            else:
                value['reply_to']=eid
            stream_id=self._get(db,'stream_id')
            if stream_id: value['stream_id']=stream_id
            db.execute('UPDATE jobs SET body=?,memory_update=NULL WHERE eid=? AND body IS NULL',
                       (json.dumps(value,ensure_ascii=False),eid))

    def set_media_candidate(self,eid,file_id,filename,content_type):
        with self.connect() as db:
            db.execute('UPDATE jobs SET media_file_id=?,media_filename=?,media_mime=? WHERE eid=? AND body IS NULL',
                       (file_id,filename,content_type,eid))

    def set_media_path(self,eid,path,filename,content_type):
        with self.connect() as db:
            db.execute('UPDATE jobs SET media_path=?,media_filename=?,media_mime=? WHERE eid=? AND body IS NULL',
                       (str(path),filename,content_type,eid))

    def set_media_started(self,eid):
        with self.connect() as db: db.execute('UPDATE jobs SET media_started=1 WHERE eid=? AND body IS NULL',(eid,))

    def cleanup_media_cache(self):
        root=self.path.parent/'generated-images'
        if not root.is_dir(): return
        with self.connect() as db:
            keep={row['media_path'] for row in db.execute("SELECT media_path FROM jobs WHERE state='pending' AND media_path IS NOT NULL AND media_file_id IS NULL AND body IS NULL")}
        try: paths=list(root.iterdir())
        except OSError: return
        for path in paths:
            if path.is_file() and str(path) not in keep:
                try: path.unlink()
                except OSError: pass

    def emotion(self,event):
        with self.connect() as db:
            row=db.execute('SELECT summary,updated FROM emotions WHERE conversation=?',
                           (conversation(event, self.identity_map),)).fetchone()
        if not row or not valid_memory(row['summary']): return {'summary':'','updated_at':None}
        return {'summary':row['summary'],'updated_at':row['updated']}

    def set_request(self,eid,request_id):
        with self.connect() as db: db.execute('UPDATE jobs SET request_id=? WHERE eid=?',(request_id,eid))

    def finish(self,eid,state,error=''):
        if state not in ('sent','failed','skipped','unknown'): raise ValueError('无效聊天处理状态')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM jobs WHERE eid=? AND state='pending'",(eid,)).fetchone()
            if not row: return
            event=json.loads(row['event'])
            if state=='sent' and event.get('chat_policy')=='purpose-v1':
                body=json.loads(row['body'])
                text=event.get('chat_input')
                action=event.get('chat_memory_action')
                if action=='clear':
                    db.execute('DELETE FROM emotions WHERE conversation=?',(row['conversation'],))
                    db.execute('DELETE FROM turns WHERE conversation=?',(row['conversation'],))
                    db.execute('UPDATE jobs SET memory_update=NULL WHERE conversation=?',(row['conversation'],))
                if not action and valid_memory(row['memory_update']):
                    db.execute('INSERT OR REPLACE INTO emotions VALUES(?,?,?)',
                               (row['conversation'],row['memory_update'],time.time()))
                if text and text.strip() and not event.get('chat_help') and not action and not event.get('chat_media') and not event.get('chat_control'):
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
            rows=db.execute('SELECT user,assistant FROM turns WHERE conversation=? ORDER BY eid DESC LIMIT 10',(conversation(event, self.identity_map),)).fetchall()
        selected=[]; size=0
        for row in rows:
            length=len(row['user'])+len(row['assistant'])
            if size+length>24000: break
            selected.append(row); size+=length
        return [message for row in reversed(selected) for message in (
            {'role':'user','content':row['user']},{'role':'assistant','content':row['assistant']})]

    def stats(self):
        with self.connect() as db:
            return dict(db.execute('SELECT state,count(*) FROM jobs GROUP BY state').fetchall())
