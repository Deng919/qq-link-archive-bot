import asyncio
import hashlib
import json

import pytest

from test_chat_worker import harness,message,until


@pytest.mark.parametrize('value,expected',[
    ('/chat 你好','你好'),('/chat\n第一行\n第二行  ','第一行\n第二行  '),
    ('/chat',''),('/chat   ',''),('/chatty hello',None),('请转发 /chat 你好',None),
    (' /chat 你好',None),('/CHAT hello',None),('https://example.org',None),(None,None),
])
def test_only_exact_chat_command_at_start_is_explicit_chat(value,expected):
    from qq_chat.commands import chat_text
    assert chat_text(value)==expected


def test_messages_with_tasks_links_and_attachment_metadata_use_normal_ai_reply(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            events=[message(101,'请归档 https://example.org/a?q=1'),
                    message(102,'/report 今天的报告'),message(103,'有人说 /chat 会触发闲聊'),
                    dict(message(104,''),attachments=[{'filename':'report.pdf','url':'https://example.org/file?secret=private'}])]
            s.answer='这份资料的用途需要结合你的目标确认。'
            s.events.extend(events)
            await until(lambda:w.state.cursor==104)
            assert len(s.ai_calls)==4 and len(s.posts)==4
            assert all(body['content']==s.answer for _,body in s.posts)
            assert s.ai_calls[0]['messages'][-1]['content']=='请归档 https://example.org/a?q=1'
            attachment_input=s.ai_calls[3]['messages'][-1]['content']
            assert 'report.pdf' in attachment_input and 'secret=private' not in attachment_input
            assert events[0]['content']=='请归档 https://example.org/a?q=1'
    asyncio.run(run())


def test_bare_chat_command_gets_local_help_without_ai(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'/chat'))
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and len(s.posts)==1
            assert '/chat' in s.posts[0][1]['content']
    asyncio.run(run())


@pytest.mark.parametrize('generated,submitted,terminal',[
    (False,False,'skipped'),(True,False,'unknown'),(True,True,'sent')],
    ids=['old-unanswered','old-answer-no-receipt','old-answer-submitted'])
def test_old_ordinary_pending_message_is_not_regenerated_or_resubmitted(tmp_path,generated,submitted,terminal):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'原本交给其他模块的内容'))
        with w.state.connect() as db:
            old=json.loads(db.execute('SELECT event FROM jobs WHERE eid=101').fetchone()[0]); old.pop('chat_receipt',None); old.pop('chat_policy',None); old['chat_input']=None
            db.execute('UPDATE jobs SET event=? WHERE eid=101',(json.dumps(old),))
        if generated: w.state.set_answer(101,'旧版自动回答')
        if submitted:
            w.state.set_request(101,'request-101')
            s.outgoing['previous']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and not s.posts
            assert w.state.stats()[terminal]==1
            assert w.state.history(message())==[]
    asyncio.run(run())


def test_legacy_generic_history_is_excluded_and_chat_prefix_is_not_remembered(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            legacy=hashlib.sha256(json.dumps(['bot','c2c','alice']).encode()).hexdigest()
            with w.state.connect() as db:
                db.execute('INSERT INTO turns VALUES(?,?,?,?,?)',
                           (9,legacy,'普通任务里的内容','旧版普通回复',1))
            s.events.append(message(101,'/chat 你好'))
            await until(lambda:w.state.cursor==101)
            assert s.ai_calls[0]['messages'][-1]=={'role':'user','content':'你好'}
            assert len(s.ai_calls[0]['messages'])==2
            s.events.append(message(102,'/chat 继续聊'))
            await until(lambda:w.state.cursor==102)
            assert s.ai_calls[1]['messages'][-3:]==[
                {'role':'user','content':'你好'},{'role':'assistant','content':'你好！'},
                {'role':'user','content':'继续聊'}]
    asyncio.run(run())
