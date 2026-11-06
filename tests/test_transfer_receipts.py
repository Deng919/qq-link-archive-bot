import asyncio
from types import SimpleNamespace

import pytest

from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content',['','   '])
def test_blank_transfer_receipt_does_not_extend_existing_chat_session(tmp_path,monkeypatch,content):
    import qq_chat.state as module
    from qq_chat.state import ChatState
    now=[1000.0]
    monkeypatch.setattr(module,'time',SimpleNamespace(time=lambda:now[0]))
    state=ChatState(tmp_path/'chat.sqlite'); state.initialize('http://127.0.0.1:17860',100,'source-a')
    state.prepare(dict(message(101,'陪我聊天'),received_at=1000))
    state.set_answer(101,'在'); state.finish(101,'sent')
    now[0]=1599.0
    state.prepare(dict(message(102,content),received_at=1599))
    assert state.pending()['event']['chat_receipt'] is True
    state.set_answer(102,'收到，信息已保存在中转，供业务模块读取。'); state.finish(102,'sent')
    now[0]=1601.0
    assert state.stats()['chat_modes']==0
    assert len(state.history(message()))==2


@pytest.mark.parametrize('event',[
    message(101,'普通中转信息'),message(101,'https://example.org/article'),
    dict(message(101,''),attachments=[{'filename':'report.pdf'}]),
],ids=['text','link','attachment'])
def test_transfer_message_gets_local_receipt_without_ai(tmp_path,event):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.ai_status=401  # Relay acknowledgments remain available without AI.
            s.events.append(event); await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and len(s.posts)==1
            assert s.posts[0][1]['content']=='收到，信息已保存在中转，供业务模块读取。'
            assert w.state.stats()['sent']==1 and w.state.history(event)==[]
            assert w.state.stats()['chat_modes']==0
    asyncio.run(run())


def test_business_receipt_closes_chat_without_treating_ack_as_chat_history(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'聊聊天')); await until(lambda:w.state.cursor==101)
            s.events.extend([message(102,'帮我归档今天的消息'),message(103,'只处理A群')])
            await until(lambda:w.state.cursor==103)
            assert not s.ai_calls and len(s.posts)==3
            assert w.state.stats()['chat_modes']==0 and w.state.history(message())==[]
    asyncio.run(run())


def test_transfer_receipt_reuses_body_and_key_when_acknowledgement_is_lost(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.drop_post=True; s.events.append(message(101,'中转内容'))
            await until(lambda:w.state.cursor==101,seconds=6)
            assert not s.ai_calls and len(s.posts)==2 and s.posts[0]==s.posts[1]
    asyncio.run(run())


def test_expired_transfer_message_does_not_send_receipt_or_block_next_message(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.extend([message(101,'旧中转信息',age=300),message(102,'新中转信息')])
            await until(lambda:w.state.cursor==102)
            assert not s.ai_calls and len(s.posts)==1
            assert s.posts[0][1]['reply_to']==102
            assert w.state.stats()['skipped']==1 and w.state.stats()['sent']==1
    asyncio.run(run())


def test_restart_queries_already_submitted_transfer_receipt_without_post_or_ai(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'https://example.org/article',age=300))
        w.state.set_answer(101,'收到，信息已保存在中转，供业务模块读取。')
        w.state.set_request(101,'request-101')
        s.outgoing['accepted']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and not s.posts
            assert w.state.stats()['sent']==1 and w.state.history(message())==[]
    asyncio.run(run())
