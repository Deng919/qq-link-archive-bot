import asyncio
import pytest
from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content',[
    '测试一下','ok','今天好累','六儿，在吗','陪我聊天','不要陪我聊天',
    '六喰是约会大作战中的角色','帮我归档今天的消息','只处理A群',
    '这条链接是什么意思 https://example.org','先忙了','回到中转','聊聊天',
])
def test_everyday_messages_reach_ai_without_wakeup_or_business_keyword_gate(tmp_path,content):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.answer='针对这条消息的正常回答'
            s.events.append(message(101,content)); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls)==1 and len(s.posts)==1
            assert s.ai_calls[0]['messages'][-1]=={'role':'user','content':content}
            assert s.posts[0][1]['content']=='针对这条消息的正常回答'
    asyncio.run(run())


def test_task_and_short_followup_share_only_the_same_users_context(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.answer='你希望整理哪个群？'
            s.events.append(message(101,'帮我整理今天的消息')); await until(lambda:w.state.cursor==101)
            s.answer='明白你的范围了。'
            s.events.append(message(102,'只处理A群')); await until(lambda:w.state.cursor==102)
            assert s.ai_calls[1]['messages'][-3:]==[
                {'role':'user','content':'帮我整理今天的消息'},
                {'role':'assistant','content':'你希望整理哪个群？'},
                {'role':'user','content':'只处理A群'}]
            s.events.append(message(103,'ok',sender='bob')); await until(lambda:w.state.cursor==103)
            assert len(s.ai_calls[2]['messages'])==2
            assert len(s.ai_calls)==3
    asyncio.run(run())
