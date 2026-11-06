import asyncio
import hashlib
import json
import time
import pytest
from test_chat_worker import harness,message,until


def test_plain_message_context_survives_worker_restart(tmp_path):
    async def run():
        from qq_chat.worker import ChatWorker
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'测试一下')); await until(lambda:w.state.cursor==101)
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            s.latest=101
            resumed=ChatWorker(w.settings,lambda k,v:notices.append((k,v)))
            running=asyncio.create_task(resumed.run())
            try:
                s.events.append(message(102,'ok'))
                await until(lambda:resumed.state.cursor==102,seconds=15)
                assert len(s.ai_calls)==2
                assert s.ai_calls[1]['messages'][-3:]==[
                    {'role':'user','content':'测试一下'},{'role':'assistant','content':'你好！'},
                    {'role':'user','content':'ok'}]
            finally:
                running.cancel()
                with pytest.raises(asyncio.CancelledError): await running
    asyncio.run(run())


def test_old_chat_mode_and_history_do_not_change_new_message_policy(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            old=hashlib.sha256(json.dumps(['explicit-chat-v1','bot','c2c','alice'],ensure_ascii=False).encode()).hexdigest()
            with w.state.connect() as db:
                w.state._set(db,'chat_modes',{old:True})
                db.execute('INSERT INTO turns VALUES(?,?,?,?,?)',(9,old,'旧业务材料','旧回复',time.time()))
            s.events.append(message(101,'测试一下')); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls)==1 and len(s.ai_calls[0]['messages'])==2
            with w.state.connect() as db:
                assert db.execute('SELECT user FROM turns WHERE eid=9').fetchone()[0]=='旧业务材料'
    asyncio.run(run())


@pytest.mark.parametrize('scene',['group','channel'])
def test_non_c2c_messages_remain_unanswered(tmp_path,scene):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(dict(message(101,'测试一下'),scene=scene))
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and not s.posts
            assert w.state.stats()['skipped']==1
    asyncio.run(run())
