import asyncio
import json
import time
import pytest
from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content',['那你生成一张你自己的图片','随便生成一张图片','调用生图工具'])
def test_chat_image_action_runs_real_generation_upload_and_proactive_pipeline(tmp_path,content):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.requested_image='金发金瞳的角色，站在阳光下'
            s.answer=''; s.memory='不应写入的候选摘要'
            s.events.append(message(101,content))
            await until(lambda:w.state.cursor==101)
            assert w.state.stats().get('sent')==1
            assert len(s.ai_calls)==len(s.image_calls)==len(s.uploads)==len(s.posts)==1
            assert s.image_calls[0]['prompt']=='金发金瞳的角色，站在阳光下'
            assert s.posts[0][1]=={'type':'file','mode':'proactive','target':'alice',
                                  'file_id':'generated-file-1','stream_id':'source-a'}
            assert w.state.history(message())==[] and w.state.emotion(message())['summary']==''
    asyncio.run(run())


@pytest.mark.parametrize('bad',[42,{},[],True,'',' '*3,'x'*8001,'private\ud800'])
def test_invalid_ai_image_action_never_calls_paid_generation(tmp_path,bad):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.requested_image=bad
            s.events.append(message(101,'随便来张图片'))
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads and not s.posts
            assert w.state.stats().get('failed')==1
    asyncio.run(run())


def test_ai_image_action_cannot_bypass_reference_attachment_boundary(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.requested_image='edit the attached picture'
            event=message(101,'改一下这个'); event['attachments']=[{'filename':'reference.png'}]
            s.events.append(event)
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads and not s.posts
    asyncio.run(run())


def test_persisted_semantic_action_recovers_without_text_reclassification(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'随便来张图片'))
        w.state.set_image_request(101,'一只阳光下的猫')
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and len(s.image_calls)==1
            assert s.image_calls[0]['prompt']=='一只阳光下的猫'
            assert s.posts[0][1]['mode']=='proactive'
    asyncio.run(run())


def test_accepted_semantic_action_recovers_after_passive_window_before_generation(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'随便来张图片',age=300))
        w.state.set_image_request(101,'一只阳光下的猫')
        with w.state.connect() as db:
            db.execute('UPDATE jobs SET created=? WHERE eid=101',(time.time()-300,))
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert w.state.stats().get('sent')==1
            assert not s.ai_calls and len(s.image_calls)==1
            assert s.posts[0][1]['mode']=='proactive'
    asyncio.run(run())


def test_image_result_context_is_isolated_from_other_users(tmp_path):
    from qq_chat.state import ChatState
    state=ChatState(tmp_path/'chat.sqlite'); state.initialize('http://127.0.0.1:17860',100,'source-a')
    state.prepare(message(101,'/image a cat')); state.set_file_answer(101,'synthetic-file'); state.finish(101,'sent')
    state.prepare(message(102,'/image a dog',sender='bob')); state.finish(102,'failed')
    assert state.image_results(message())==[{'state':'sent'}]
    assert state.image_results(message(sender='bob'))==[{'state':'failed'}]


def test_completed_image_status_reaches_next_text_call_without_image_prompt(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'/image private-image-description'))
            await until(lambda:w.state.cursor==101)
            s.events.append(message(102,'图片发出了吗'))
            await until(lambda:w.state.cursor==102)
            prompt=s.ai_calls[0]['messages'][0]['content']
            assert '"state": "sent"' in prompt and 'private-image-description' not in prompt
            assert len(s.image_calls)==1
    asyncio.run(run())
