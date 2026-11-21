"""Account-bound Weixin backend; all calls run on its owning executor thread."""
import hashlib
import json
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET

from ..channels import ChannelError
from .receive import ReceiveAdapter

DLL_PATH = Path(r'C:\Program Files\Tencent\Weixin\4.2.0.53\Weixin.dll')
DLL_HASH = 'ac6b174d98ee1b69e95c99a7a39c3197c8c167b7c6d32f5b72c7a7659c104825'


def normalize_content(content, raw_type):
    """Extract card metadata locally; never fetch a URL or expose media tokens."""
    if not isinstance(content, str): return '[未解析消息]', {'kind':'unparsed'}
    if (raw_type & 0xffffffff) != 49:
        return content, {'kind':'image' if raw_type & 0xffffffff == 3 else 'text'}
    unparsed = ('[未解析微信卡片]', {'kind':'unparsed'})
    if len(content)>2*1024*1024 or re.search(r'<!\s*(DOCTYPE|ENTITY)', content,re.I): return unparsed
    try:
        pos=content.find('<')
        if pos<0: return unparsed
        root=ET.fromstring(content[pos:])
        apps=[root] if root.tag=='appmsg' else root.findall('appmsg') if root.tag=='msg' else []
        if len(apps)!=1:return unparsed
        app=apps[0]; kind=int(app.findtext('type') or 0)
        fields={tag:(app.findtext(tag) or '')[:8000] for tag in ('title','des','url')}
        name='link' if kind==5 else 'file' if kind==6 else 'card'
        text='\n'.join(v for v in fields.values() if v)
        return text or '[微信卡片]',dict(fields,kind=name,subtype=kind)
    except (ValueError,ET.ParseError):return unparsed


class NativeBackend:
    def __init__(self, directory, expected_nickname, target_nickname):
        import os
        import psutil
        from . import database
        self.directory=Path(directory).resolve()
        self.directory.mkdir(parents=True,exist_ok=True)
        self.expected_nickname=expected_nickname
        os.environ['WECHATAUTO_KEYS_DIR']=str(self.directory/'keys')
        active={}
        for proc in psutil.process_iter(['name','exe']):
            if (proc.info['name'] or '').lower()!='weixin.exe':continue
            if os.path.normcase(proc.info['exe'] or '')!=os.path.normcase(r'C:\Program Files\Tencent\Weixin\Weixin.exe'):continue
            try:
                for mapping in proc.memory_maps():
                    for parent in Path(mapping.path).parents:
                        if parent.name.lower()=='db_storage':
                            active.setdefault(parent.parent.resolve(),set()).add(proc.pid);break
            except (psutil.NoSuchProcess,psutil.AccessDenied):pass
        if len(active)!=1:raise ChannelError('account_not_unique')
        account,pids=next(iter(active.items()))
        selected=[pid for pid in pids if any(Path(m.path)==DLL_PATH for m in psutil.Process(pid).memory_maps())]
        if len(selected)!=1 or hashlib.sha256(DLL_PATH.read_bytes()).hexdigest()!=DLL_HASH:
            raise ChannelError('unsupported_version')
        self.pid=selected[0];self.account=account
        self.process_started=psutil.Process(self.pid).create_time()
        class BoundDB(database.WeChatDB):
            def _find_weixin_pids(self):return [selected[0]]
            def _try_other_accounts(self):return False
            def _select_account_by_keys(self,candidates):return False
            def _stable_key_dirs(inner):return [str(self.directory/'keys')]
            def _collect_db_files(inner):
                return [item for item in super()._collect_db_files()
                        if Path(item[1]).name=='contact.db' or
                        (Path(item[1]).name.startswith('message_') and Path(item[1]).stem[8:].isdigit())]
        self.db=BoundDB(db_dir=str(account.parent),account=account.name,
                        workdir=str(self.directory/'decrypted'),keys_file=str(self.directory/'keys.dpapi'))
        if Path(self.db.account_dir).resolve()!=account:raise ChannelError('account_changed')
        own=self.db.get_self_info()
        if own.get('nick_name')!=expected_nickname:raise ChannelError('account_changed')
        self.owner=own['username']
        contacts=self.db.search_contact(target_nickname)
        matches={c['username'] for c in contacts if c.get('remark')==target_nickname or c.get('nick_name')==target_nickname}
        if len(matches)!=1:raise ChannelError('recipient_not_unique')
        self.peer=next(iter(matches))
        self.receiver=None

    def guard(self):
        import psutil
        proc=psutil.Process(self.pid)
        if proc.create_time()!=self.process_started:raise ChannelError('process_changed')
        maps=proc.memory_maps()
        if not any(Path(m.path)==DLL_PATH for m in maps):raise ChannelError('process_changed')
        accounts=set()
        for mapping in maps:
            for parent in Path(mapping.path).parents:
                if parent.name.lower()=='db_storage':
                    accounts.add(parent.parent.resolve());break
        if accounts!={self.account}:
            raise ChannelError('account_mapping_changed')
        own=self.db.get_self_info()
        if own.get('nick_name')!=self.expected_nickname or own.get('username')!=self.owner:
            raise ChannelError('account_changed')

    def attach_store(self, store):
        # Receive cursors and normalized delivery use the same SQLite transaction.
        self.receiver=ReceiveAdapter(self.db,str(store.path))
        with self.receiver._state:
            row=self.receiver._state.execute("SELECT value FROM meta WHERE key='native_account'").fetchone()
            binding=hashlib.sha256(self.owner.encode()).hexdigest()
            if row and json.loads(row[0])!=binding:raise ChannelError('account_changed')
            store._set(self.receiver._state,'native_account',binding)
        self.guard()
        # Bootstrap at current tail; service never replays old messages into AI.
        self.poll_store(store)

    def poll_store(self, store):
        self.guard()
        def deliver(connection, rows):
            for row in rows:
                if row.get('sender_username')!=self.peer:continue
                # Old messages arriving after a downtime must retain original time.
                content,card=normalize_content(row.get('content'),row['rawlocal_type'])
                attachments=[]
                if card['kind']=='file':
                    info=row.get('file') or {}
                    attachments=[{'filename':card.get('title','file'),
                        'size':info.get('size'),'content_type':'application/octet-stream',
                        'state':info.get('status','pending')}]
                elif card['kind']=='image':
                    attachments=[{'filename':'received-image','content_type':'image/jpeg','state':'thumbnail_or_pending'}]
                    content='[收到图片；尚未读取图片内容]'
                event={'platform':'wechat','account':self.owner,'scene':'c2c','sender':self.peer,
                    'message_id':f"{row['shard']}:{row['local_id']}",
                    'timestamp':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(row['create_time'])),
                    'received_at':float(row['create_time']),'content':content,'attachments':attachments,
                    'raw':{'type':row['rawlocal_type'],'server_id':row['server_id'],'card':card}}
                store.ingest_normalized(event,connection=connection)
        self.receiver.poll(self.peer,limit=100,sink=deliver)

    def send_text(self,target,content,**kwargs):
        if target!=self.peer:raise ChannelError('target_not_allowed')
        self.guard()
        from .send import send_native
        return send_native(self,content=content)

    def send_file(self,target,path,info,**kwargs):
        if target!=self.peer:raise ChannelError('target_not_allowed')
        self.guard()
        from .send import send_native
        import shutil
        name=info['filename']
        if (not name or name in ('.','..') or name[-1] in '. '
                or any(c in name for c in '\\/:<>"|?*') or len(name)>180):
            raise ChannelError('invalid_filename')
        rid=kwargs.get('request_id')
        if not isinstance(rid,str) or not re.fullmatch('[0-9a-f]{32}',rid):raise ChannelError('invalid_request_id')
        stage=self.directory/'send-files'/rid
        stage.mkdir(parents=True,exist_ok=True)
        destination=stage/name
        shutil.copyfile(path,destination)
        return send_native(self,path=destination,info=info)

    def close(self):
        if self.receiver:self.receiver.close()
