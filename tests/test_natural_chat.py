import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content,active,expected',[
    ('六儿，在吗',False,('六儿，在吗',True)),
    ('六喰，陪我聊会儿',False,('六喰，陪我聊会儿',True)),
    ('六儿，我今天好累',False,('六儿，我今天好累',True)),
    ('六儿在吗',False,('六儿在吗',True)),
    ('陪我聊天',False,('陪我聊天',True)),
    ('能陪我聊会儿吗',False,('能陪我聊会儿吗',True)),
    ('我想和你聊聊',False,('我想和你聊聊',True)),
    ('想找你说说话',False,('想找你说说话',True)),
    ('他说陪我聊天',False,(None,None)),
    ('不要陪我聊天',False,(None,None)),
    ('有人说六儿，在吗',False,(None,None)),
    ('“六儿，在吗”',False,(None,None)),
    ('六喰是约会大作战中的角色',False,(None,None)),
    ('六儿，帮我归档今天的消息',False,(None,False)),
    ('请帮我转发今天的报告',True,(None,False)),
    ('帮我把这些消息归档',True,(None,False)),
    ('先忙了',True,(None,False)),('下次再聊',True,(None,False)),
    ('我先去忙一会儿啦',True,(None,False)),('我们下次再聊吧',True,(None,False)),
    ('六儿，今天先聊到这里吧',True,(None,False)),
    ('六儿，把这个链接存一下',False,(None,False)),
    ('六儿，查询订单123',False,(None,False)),
    ('六儿，归档本周消息',False,(None,False)),
    ('六儿，归档',False,(None,False)),
    ('六儿，可以帮我归档今天的消息吗',False,(None,False)),
    ('六儿帮我归档今天的消息',True,(None,False)),
    ('六儿请转发这些消息',True,(None,False)),
    ('六儿，你能帮我归档今天的消息吗',False,(None,False)),
    ('六儿，您可以帮我转发报告吗',False,(None,False)),
    ('六儿，晚安',False,(None,False)),('先忙了',False,(None,None)),
    ('他说下次再聊',True,('他说下次再聊',None)),
    ('六儿，我今天不想归档资料，只想聊聊天',False,('六儿，我今天不想归档资料，只想聊聊天',True)),
])
def test_natural_selection_is_conservative_and_tasks_take_priority(content,active,expected):
    from qq_chat.commands import select_chat
    assert select_chat(message(content=content),active)==expected


def test_natural_wake_continues_and_farewell_returns_to_relay(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'六儿，我今天好累')); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls)==1 and len(s.posts)==1
            assert s.ai_calls[0]['messages'][-1]['content']=='六儿，我今天好累'
            s.events.append(message(102,'事情有点多')); await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==2
            s.events.append(message(103,'先忙了')); await until(lambda:w.state.cursor==103)
            assert len(s.ai_calls)==2 and len(s.posts)==3
            s.events.append(message(104,'普通业务补充')); await until(lambda:w.state.cursor==104)
            assert len(s.ai_calls)==2 and len(s.posts)==4
    asyncio.run(run())


def test_direct_chat_request_without_name_replies_and_opens_session(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'陪我聊天')); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls)==1 and len(s.posts)==1
            assert s.ai_calls[0]['messages'][-1]=={'role':'user','content':'陪我聊天'}
            assert w.state.stats()['chat_modes']==1
            s.events.append(message(102,'今天有点累')); await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==2
    asyncio.run(run())


@pytest.mark.parametrize('task_content',['六儿，帮我归档今天的消息','六儿，归档本周消息','六儿，可以帮我归档今天的消息吗','六儿，你能帮我归档今天的消息吗'])
def test_business_request_acknowledges_and_does_not_leak_followup(tmp_path,task_content):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'六儿，在吗')); await until(lambda:w.state.cursor==101)
            s.events.extend([message(102,task_content),message(103,'只处理A群')])
            await until(lambda:w.state.cursor==103)
            assert len(s.ai_calls)==1 and len(s.posts)==3
            assert w.state.stats()['chat_modes']==0
    asyncio.run(run())


def test_session_expires_and_successful_plain_chat_renews_deadline(tmp_path,monkeypatch):
    import qq_chat.state as module
    from qq_chat.state import ChatState
    clock=[1000.0]
    monkeypatch.setattr(module,'time',SimpleNamespace(time=lambda:clock[0]))
    s=ChatState(tmp_path/'chat.sqlite'); s.initialize('http://127.0.0.1:17860',100,'source-a')
    def current(eid,text): return dict(message(eid,text),received_at=clock[0])
    s.prepare(current(101,'六儿，在吗')); s.set_answer(101,'在'); s.finish(101,'sent')
    clock[0]=1599.0
    s.prepare(current(102,'继续聊')); assert s.pending()['event']['chat_input']=='继续聊'
    s.set_answer(102,'嗯'); s.finish(102,'sent')
    clock[0]=1800.0
    assert s.stats()['chat_modes']==1
    clock[0]=2200.0
    s.prepare(current(103,'此时是任务补充'))
    assert s.pending()['event']['chat_input'] is None and s.stats()['chat_modes']==0


def test_old_boolean_chat_switch_is_not_kept_open_indefinitely(tmp_path):
    from qq_chat.state import ChatState,conversation
    s=ChatState(tmp_path/'chat.sqlite'); s.initialize('http://127.0.0.1:17860',100,'source-a')
    with s.connect() as db: s._set(db,'chat_modes',{conversation(message()):True})
    s.prepare(message(101,'普通业务内容'))
    assert s.pending()['event']['chat_input'] is None


def test_legacy_business_turn_is_not_sent_in_new_chat_context(tmp_path):
    async def run():
        from qq_chat.state import conversation
        async with harness(tmp_path) as (s,w,notices,task):
            with w.state.connect() as db:
                db.execute('INSERT INTO turns VALUES(?,?,?,?,?)',
                           (10,conversation(message()),'帮我归档A群的消息','旧的错误回复',time.time()))
            s.events.append(message(101,'六儿，在吗')); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls[0]['messages'])==2
    asyncio.run(run())


@pytest.mark.parametrize('generated,submitted,terminal',[(False,False,'skipped'),(True,False,'unknown'),(True,True,'sent')])
def test_legacy_pending_business_selection_is_never_generated_or_resubmitted(tmp_path,generated,submitted,terminal):
    def seed(s,w):
        from qq_chat.state import conversation
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        task_event=message(101,'六儿，帮我归档今天的消息')
        w.state.prepare(task_event)
        with w.state.connect() as db:
            row=db.execute('SELECT event FROM jobs WHERE eid=101').fetchone()
            legacy=json.loads(row[0]); legacy.update(chat_input=task_event['content'],chat_mode=None,chat_silent=False)
            legacy.pop('chat_session',None)
            legacy.pop('chat_receipt',None)
            db.execute('UPDATE jobs SET event=? WHERE eid=101',(json.dumps(legacy),))
            w.state._set(db,'chat_modes',{conversation(task_event):time.time()+600})
        if generated: w.state.set_answer(101,'旧版错误生成的业务回答')
        if submitted:
            w.state.set_request(101,'request-101'); s.outgoing['old']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and not s.posts
            assert w.state.stats()[terminal]==1 and w.state.stats()['chat_modes']==0
            assert w.state.history(message())==[]
    asyncio.run(run())
