import asyncio

import pytest

from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content,enabled,attachments,expected',[
    ('聊聊天',False,[],(None,True)),('回到中转',True,[],(None,False)),
    ('今天好累',True,[],('今天好累',None)),('今天好累',False,[],(None,None)),
    ('/chat 你好',False,[],('你好',None)),('/report 今天',True,[],(None,False)),
    ('帮我归档 https://example.org',True,[],(None,False)),
    ('www.example.org',True,[],(None,False)),
    ('文件请收好',True,[{'filename':'a.pdf'}],(None,False)),
    ('/chat https://example.org',True,[],(None,False)),
])
def test_chat_selection_respects_mode_and_transfer_content(content,enabled,attachments,expected):
    from qq_chat.commands import select_chat
    assert select_chat(dict(message(content=content),attachments=attachments),enabled)==expected


def test_switch_once_then_chat_without_prefix_and_return_to_relay(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'聊聊天')); await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and len(s.posts)==1
            assert w.state.history(message())==[]
            s.events.append(message(102,'今天好累')); await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==1
            assert s.ai_calls[0]['messages'][-1]=={'role':'user','content':'今天好累'}
            s.events.append(message(103,'回到中转')); await until(lambda:w.state.cursor==103)
            assert len(s.ai_calls)==1 and len(s.posts)==3
            s.events.append(message(104,'普通任务内容')); await until(lambda:w.state.cursor==104)
            assert len(s.ai_calls)==1 and len(s.posts)==4
            assert w.state.history(message())==[{'role':'user','content':'今天好累'},
                                                {'role':'assistant','content':'你好！'}]
    asyncio.run(run())


def test_active_chat_still_keeps_links_files_and_business_commands_out_of_ai(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'聊聊天')); await until(lambda:w.state.cursor==101)
            s.events.extend([message(102,'https://example.org/a'),message(103,'/report 今日'),
                             dict(message(104,'文件说明'),attachments=[{'filename':'a.pdf'}]),
                             message(105,'www.example.org')])
            await until(lambda:w.state.cursor==105)
            assert not s.ai_calls and len(s.posts)==5
            s.events.append(message(106,'六儿，继续说话')); await until(lambda:w.state.cursor==106)
            assert len(s.ai_calls)==1 and len(s.ai_calls[0]['messages'])==2
    asyncio.run(run())


def test_chat_switch_is_per_user_and_one_shot_chat_does_not_enable_other_user(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.extend([message(101,'聊聊天'),message(102,'普通任务',sender='bob'),
                             message(103,'/chat 单次问候',sender='bob'),message(104,'仍是任务',sender='bob'),
                             message(105,'我继续聊天')])
            await until(lambda:w.state.cursor==105)
            assert len(s.ai_calls)==2
            assert [p['messages'][-1]['content'] for p in s.ai_calls]==['单次问候','我继续聊天']
    asyncio.run(run())


def test_chat_switch_survives_worker_restart(tmp_path):
    async def run():
        from qq_chat.worker import ChatWorker
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'聊聊天')); await until(lambda:w.state.cursor==101)
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            s.latest=101
            resumed=ChatWorker(w.settings,lambda k,v:notices.append((k,v)))
            running=asyncio.create_task(resumed.run())
            try:
                s.events.append(message(102,'重启后直接说话'))
                await until(lambda:resumed.state.cursor==102,seconds=15)
                assert len(s.ai_calls)==1 and s.ai_calls[0]['messages'][-1]['content']=='重启后直接说话'
            finally:
                running.cancel()
                with pytest.raises(asyncio.CancelledError): await running
    asyncio.run(run())


def test_expired_open_does_not_enable_but_expired_close_still_disables(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.extend([message(101,'聊聊天',age=300),message(102,'不应进入AI')])
            await until(lambda:w.state.cursor==102)
            assert not s.ai_calls and len(s.posts)==1
            s.events.append(message(103,'聊聊天')); await until(lambda:w.state.cursor==103)
            s.events.extend([message(104,'回到中转',age=300),message(105,'仍不应进入AI')])
            await until(lambda:w.state.cursor==105)
            assert not s.ai_calls and len(s.posts)==3
    asyncio.run(run())


@pytest.mark.parametrize('notice_state,send_status', [('failed',409),('unknown',202)])
def test_unconfirmed_open_keeps_later_text_in_relay(tmp_path,notice_state,send_status):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.send_state=notice_state; s.send_status=send_status
            s.events.append(message(101,'聊聊天')); await until(lambda:w.state.cursor==101)
            s.send_state='sent'; s.send_status=202
            s.events.append(message(102,'此时仍是普通业务文字'))
            await until(lambda:w.state.cursor==102)
            assert not s.ai_calls
            assert w.state.stats()['chat_modes']==0
    asyncio.run(run())


def test_expired_saved_open_notice_rejected_on_recovery_does_not_enable(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'聊聊天',age=300))
        w.state.set_answer(101,'旧的开启确认')
        s.send_status=409
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and w.state.stats()['chat_modes']==0
    asyncio.run(run())
