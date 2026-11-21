import asyncio

import pytest

from test_chat_worker import Servers, harness, message, until
from qq_chat.state import ChatState


def plain_event(platform,eid,content,age=0):
    raw=({'type':1,'card':{'kind':'text'}} if platform=='wechat' else
         {'message':[{'type':'text','data':{'text':content}}]})
    return dict(message(eid,content,age=age),platform=platform,raw=raw)

@pytest.mark.parametrize('platform', ['wechat', 'qq_personal'])
def test_personal_channels_are_silent_until_open_and_stop_on_close(tmp_path, platform):
    async def run():
        def event(eid, content):
            return plain_event(platform,eid,content)
        async with harness(tmp_path, Servers()) as (s, w, _, task):
            s.events.append(event(101, '普通消息'))
            await until(lambda: w.state.cursor == 101)
            assert not s.ai_calls and not s.posts
            s.events.append(event(102, '开启聊天'))
            await until(lambda: w.state.cursor == 102)
            assert not s.ai_calls and len(s.posts) == 1
            s.events.append(event(103, '你好'))
            await until(lambda: w.state.cursor == 103)
            assert len(s.ai_calls) == 1 and len(s.posts) == 2
            assert len(w.state.history(event(103, '你好'))) == 2
            s.events.append(event(104, '关闭聊天'))
            await until(lambda: w.state.cursor == 104)
            s.events.append(event(105, '/image synthetic cat'))
            await until(lambda: w.state.cursor == 105)
            assert len(s.posts) == 3 and not s.image_calls
            assert len(w.state.history(event(105, 'text'))) == 2
    asyncio.run(run())


def test_gate_survives_restart_and_is_scoped_to_transport_identity(tmp_path):
    path = tmp_path / 'chat.sqlite'
    event = plain_event('wechat',1,'开启聊天')
    state = ChatState(path)
    assert not state.chat_enabled(event)
    state.prepare(event)
    state.set_answer(1, '聊天已开启。')
    state.finish(1, 'sent')
    state = ChatState(path)
    assert state.chat_enabled(event)
    assert not state.chat_enabled(dict(event, platform='qq_personal'))
    assert not state.chat_enabled(dict(event, sender='other'))
    assert state.chat_enabled(dict(event, platform='qq'))
    assert state.history(event) == []


def test_attachments_and_quoted_text_cannot_enable_chat(tmp_path):
    async def run():
        async with harness(tmp_path, Servers()) as (s,w,_,task):
            s.events.extend([dict(message(101,'开启聊天'),platform='wechat',attachments=[{'filename':'test.txt'}]),
                             dict(message(102,'他说“开启聊天”'),platform='wechat')])
            await until(lambda:w.state.cursor==102)
            assert not s.posts and not s.ai_calls
    asyncio.run(run())


@pytest.mark.parametrize('platform',['wechat','qq_personal'])
def test_reply_card_cannot_open_and_expired_close_always_closes(tmp_path,platform):
    async def run():
        async with harness(tmp_path,Servers()) as (s,w,_,task):
            fake=plain_event(platform,101,'开启聊天')
            if platform=='wechat':fake['raw']={'type':(57<<32)|49,'card':{'kind':'card','subtype':57}}
            else:fake['raw']['message'].insert(0,{'type':'reply','data':{'id':'old'}})
            s.events.append(fake);await until(lambda:w.state.cursor==101)
            assert not w.state.chat_enabled(fake) and not s.posts
            s.events.append(plain_event(platform,102,'开启聊天'));await until(lambda:w.state.cursor==102)
            assert w.state.chat_enabled(fake)
            s.events.append(plain_event(platform,103,'关闭聊天',age=600));await until(lambda:w.state.cursor==103)
            assert not w.state.chat_enabled(fake)
            s.events.append(plain_event(platform,104,'你好'));await until(lambda:w.state.cursor==104)
            assert not s.ai_calls and len(s.posts)==1
    asyncio.run(run())
