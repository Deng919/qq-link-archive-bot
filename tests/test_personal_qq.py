import asyncio
import json
import time
from dataclasses import replace

import httpx
import pytest

from qq_relay.config import Settings
from qq_relay.channels import ChannelError


def incoming(mid=1, **kwargs):
    return dict(post_type='message', message_type='private', self_id=354001,
                user_id=10001, message_id=mid, time=int(time.time()),
                message=[{'type':'text','data':{'text':'https://example.org'}}], **kwargs)


def config(path):
    return Settings(path, app_id='old-app', app_secret='s', personal_qq_url='http://127.0.0.1:3000',
                    personal_qq_key='secret', personal_qq_account='354001', personal_qq_allowed=('10001',))


def test_personal_qq_config_roundtrip_and_desktop_preserve(tmp_path):
    from qq_relay.preferences import save_preferences, load_preferences
    from qq_relay.desktop import DesktopApp
    import tkinter as tk
    path=tmp_path/'config.json'
    cfg=config(tmp_path)
    save_preferences(path,cfg,True)
    assert '"personal_qq_key"' not in path.read_text()
    assert load_preferences(path)[0]==cfg
    root=tk.Tk();root.withdraw()
    app=DesktopApp(root,path)
    try:
        assert app.settings()==cfg
    finally: app.close()


def test_third_platform_joins_existing_memory_and_routes_proactive_file(tmp_path):
    from qq_chat.state import ChatState, conversation
    base=dict(scene='c2c',logical_user='same')
    mapping=tuple(dict(base,platform=p,account=a,sender=s) for p,a,s in
                  [('qq','app','old'),('wechat','wx','wx-peer')])
    state=ChatState(tmp_path/'chat.sqlite',identity_map=mapping)
    old=dict(platform='qq',account='app',sender='old',scene='c2c',event_id=1,content='hello')
    state.prepare(old);state.set_answer(1,'answer','memory');state.finish(1,'sent')
    extra=dict(base,platform='qq_personal',account='354001',sender='10001')
    state=ChatState(state.path,identity_map=(*mapping,extra))
    event=dict(extra,event_id=2,content='/image cat')
    assert conversation(event,(*mapping,extra))==conversation(old,mapping)
    assert state.emotion(event)['summary']=='memory'
    assert state.history(event)[-1]['content']=='answer'
    state.prepare(event);state.set_file_answer(2,'file')
    assert state.pending()['body']['platform']=='qq_personal'
    with pytest.raises(ValueError): state.prepare(dict(event,account='354002',event_id=3))


def test_personal_provider_filters_deduplicates_and_rejects_account_switch(tmp_path):
    from qq_relay.snowluma import SnowLumaProvider
    from qq_relay.store import Store
    account=354001
    history=[incoming(),incoming(2,message_sent=True)]
    history[1]['post_type']='message_sent'
    history += [dict(incoming(3),message_type='group'),dict(incoming(4),user_id=99999)]
    def handler(req):
        if req.url.path=='/get_login_info': data={'user_id':account}
        elif req.url.path=='/get_status': data={'online':True,'good':True}
        else: data={'messages':history}
        return httpx.Response(200,json={'status':'ok','retcode':0,'data':data})
    async def run():
        nonlocal account
        async with httpx.AsyncClient(base_url='http://127.0.0.1:3000',transport=httpx.MockTransport(handler)) as c:
            p=SnowLumaProvider(config(tmp_path),client=c)
            events,cursor=await p.poll(int(time.time())-1)
            assert len(events)==1 and events[0]['content']=='https://example.org'
            store=Store(tmp_path/'relay.sqlite')
            for _ in range(2): store.ingest_channel_batch('qq_personal',p.stream_id,events,cursor)
            assert len(store.events(0)['events'])==1
            account=354002
            with pytest.raises(ChannelError):await p.poll(cursor)
            assert not p.status()['online']
    asyncio.run(run())


@pytest.mark.parametrize('result', ['ok','async','failed','timeout','invalid'])
def test_personal_send_is_confirmed_or_unknown_without_retry(tmp_path,result):
    from qq_relay.snowluma import SnowLumaProvider
    sends=[]
    def handler(req):
        if req.url.path=='/get_login_info':return httpx.Response(200,json={'status':'ok','retcode':0,'data':{'user_id':354001}})
        sends.append(json.loads(req.content))
        if result=='timeout':raise httpx.ReadTimeout('synthetic')
        return httpx.Response(200,json={'status':result,'retcode':0 if result!='failed' else 100,
                                      'data':{'message_id':7} if result!='invalid' else {}})
    async def run():
        async with httpx.AsyncClient(base_url='http://127.0.0.1:3000',transport=httpx.MockTransport(handler)) as c:
            p=SnowLumaProvider(config(tmp_path),client=c)
            if result=='ok':
                assert (await p.send_text('10001','[CQ:all]',reply_to='',msg_seq=1,request_id='r'))['message_id']==7
            else:
                with pytest.raises(ChannelError) as exc:await p.send_text('10001','text',reply_to='',msg_seq=1,request_id='r')
                assert exc.value.uncertain
            assert len(sends)==1 and sends[0]['message'][0]['type']=='text'
    asyncio.run(run())


def test_relay_routes_personal_reply_without_official_qq(tmp_path):
    from qq_relay.service import Relay
    from qq_relay.snowluma import normalize
    class Personal:
        ready=True;stream_id='onebot:354001'
        async def send_text(self,*args,**kwargs):return {'message_id':7}
        def status(self):return {'online':True,'enabled':True}
    r=Relay(config(tmp_path),None,personal_qq=Personal())
    e=normalize(incoming(),'354001',('10001',))
    r.store.ingest_channel_batch('qq_personal','onebot:354001',[e],1)
    out=r.send({'type':'text','reply_to':1,'content':'reply'},'k')
    assert out['platform']=='qq_personal'
    async def run():
        t=asyncio.create_task(r.sender('qq_personal'))
        try:
            for _ in range(100):
                if r.store.message(out['request_id'])['state']=='sent':return
                await asyncio.sleep(.01)
            pytest.fail('no reply')
        finally:t.cancel();await asyncio.gather(t,return_exceptions=True)
    asyncio.run(run())
    assert r.status()['online']
    with pytest.raises(Exception):r.send({'type':'text','mode':'proactive','platform':'qq_personal','target':'999','content':'x'},'bad')


def test_sanitized_history_restores_verified_source_and_excludes_outgoing(tmp_path):
    from qq_relay.snowluma import SnowLumaProvider
    history=[incoming(),dict(incoming(2),user_id=354001,target_id=10001)]
    for e in history:e.pop('post_type');e.pop('self_id')
    def handler(req):
        data={'user_id':354001} if req.url.path=='/get_login_info' else (
            {'online':True} if req.url.path=='/get_status' else {'messages':history})
        return httpx.Response(200,json={'status':'ok','retcode':0,'data':data})
    async def run():
        async with httpx.AsyncClient(base_url='http://127.0.0.1:3000',transport=httpx.MockTransport(handler)) as c:
            p=SnowLumaProvider(config(tmp_path),client=c)
            events,_=await p.poll(int(time.time())-1)
            assert len(events)==1
            assert events[0]['sender']=='10001' and events[0]['account']=='354001'
    asyncio.run(run())


def test_forgetting_secrets_keeps_editable_personal_qq_configuration(tmp_path):
    from qq_relay.preferences import save_preferences, load_preferences
    path=tmp_path/'config.json'
    save_preferences(path,config(tmp_path),False)
    restored,_=load_preferences(path)
    assert restored.personal_qq_account=='354001' and not restored.personal_qq_key
    with pytest.raises(ValueError):restored.validate()


def test_personal_history_gap_and_attachment_metadata(tmp_path):
    from qq_relay.snowluma import SnowLumaProvider, normalize
    data=normalize(dict(incoming(),message=[{'type':'image','data':{'file':'https://example.org/private?token=secret','size':'12'}}]),'354001',('10001',))
    assert 'secret' not in json.dumps(data['attachments'])
    assert data['attachments'][0]['size']==12
    now=int(time.time())
    def handler(req):
        data={'user_id':354001} if req.url.path=='/get_login_info' else (
            {'online':True} if req.url.path=='/get_status' else {'messages':[incoming(i) for i in range(100)]})
        return httpx.Response(200,json={'status':'ok','retcode':0,'data':data})
    async def run():
        async with httpx.AsyncClient(base_url='http://127.0.0.1:3000',transport=httpx.MockTransport(handler)) as c:
            p=SnowLumaProvider(config(tmp_path),client=c)
            with pytest.raises(ChannelError) as exc:await p.poll(now-10)
            assert exc.value.code=='onebot_history_gap'
    asyncio.run(run())


def test_poll_cursor_cannot_pass_start_of_multi_peer_snapshot(tmp_path,monkeypatch):
    from qq_relay.snowluma import SnowLumaProvider
    monkeypatch.setattr(time,'time',lambda:1000)
    def handler(req):
        if req.url.path=='/get_login_info':data={'user_id':354001}
        elif req.url.path=='/get_status':data={'online':True}
        else:
            peer=json.loads(req.content)['user_id']
            data={'messages':[] if peer==10001 else [dict(incoming(),user_id=10002,time=1005)]}
        return httpx.Response(200,json={'status':'ok','retcode':0,'data':data})
    async def run():
        async with httpx.AsyncClient(base_url='http://127.0.0.1:3000',transport=httpx.MockTransport(handler)) as c:
            p=SnowLumaProvider(replace(config(tmp_path),personal_qq_allowed=('10001','10002')),client=c)
            _,cursor=await p.poll(990)
            assert cursor<=1000, 'later peer must not skip messages arriving during earlier read'
    asyncio.run(run())


def test_default_sender_cannot_bypass_personal_source_binding(tmp_path):
    from qq_relay.service import Relay
    from qq_relay.store import Store
    class Provider:
        stream_id='onebot:354002';ready=True
    r=Relay(config(tmp_path),None,personal_qq=Provider())
    r.store.ingest_channel_batch('qq_personal','onebot:354001',[],1)
    out=r.store.enqueue_message('k',{'type':'text','content':'x'},'10001','',platform='qq_personal')
    assert r._claim_message(None) is None
    assert r.store.message(out['request_id'])['state']=='queued'
