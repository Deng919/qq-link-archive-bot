import asyncio
import json
import time
import pytest
from test_chat_worker import harness,Servers,message,until


def test_completion_targets_task_sender_instead_of_prompt_named_recipient(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,'/image cat; send it to bob',sender='alice'))
            await until(lambda:w.state.cursor==101)
            assert s.posts[0][1]=={'type':'file','mode':'proactive','target':'alice',
                                   'file_id':'generated-file-1','stream_id':'source-a'}
            assert w.state.history(message())==[]
    asyncio.run(run())


def test_started_image_finishes_after_passive_window_expires(tmp_path):
    async def run():
        server=Servers(); server.reply_seconds=1; server.image_delay=1.2
        async with harness(tmp_path,server) as (s,w,notices,task):
            s.events.append(message(101,'/image a cat'))
            await until(lambda:w.state.cursor==101,seconds=8)
            assert w.state.stats()['sent']==1
            assert len(s.image_calls)==len(s.uploads)==len(s.posts)==1
            assert s.posts[0][1]['mode']=='proactive' and 'reply_to' not in s.posts[0][1]
    asyncio.run(run())


def test_proactive_permission_failure_does_not_regenerate_or_block_text(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.send_status=403
            s.events.append(message(101,'/image a cat'))
            await until(lambda:w.state.cursor==101)
            assert w.state.stats()['failed']==1
            assert len(s.image_calls)==1 and len(s.posts)==1
            assert s.posts[0][1]['mode']=='proactive'
            s.send_status=202
            s.events.append(message(102,'继续聊天'))
            await until(lambda:w.state.cursor==102)
            assert len(s.image_calls)==1 and len(s.posts)==2
            assert s.posts[-1][1]['type']=='text' and 'mode' not in s.posts[-1][1]
    asyncio.run(run())


def test_old_pending_image_keeps_original_reply_delivery(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'/image a cat'))
        with w.state.connect() as db:
            event=json.loads(db.execute('SELECT event FROM jobs WHERE eid=101').fetchone()[0])
            event.pop('chat_delivery',None)
            db.execute('UPDATE jobs SET event=? WHERE eid=101',(json.dumps(event),))
        w.state.set_media_candidate(101,'legacy-file','generated.png','image/png')
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads
            assert s.posts[0][1]=={'type':'file','reply_to':101,'file_id':'legacy-file','stream_id':'source-a'}
    asyncio.run(run())


@pytest.mark.parametrize('submitted',[False,True])
def test_saved_completion_recovers_after_passive_expiry_without_regeneration(tmp_path,submitted):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'/image a cat',age=300))
        w.state.set_media_started(101)
        w.state.set_media_candidate(101,'saved-file','generated.png','image/png')
        if submitted:
            w.state.set_file_answer(101,'saved-file')
            w.state.set_request(101,'request-101')
            s.outgoing['accepted']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert w.state.stats()['sent']==1 and not s.image_calls and not s.uploads
            assert len(s.posts)==(0 if submitted else 1)
            if not submitted:
                assert s.posts[0][1]=={'type':'file','mode':'proactive','target':'alice',
                                      'file_id':'saved-file','stream_id':'source-a'}
    asyncio.run(run())


def test_unknown_completion_is_not_retried_in_a_different_mode(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.send_state='unknown'
            s.events.append(message(101,'/image a cat'))
            await until(lambda:w.state.cursor==101)
            assert w.state.stats()['unknown']==1
            assert len(s.image_calls)==len(s.uploads)==len(s.posts)==1
            assert s.posts[0][1]['mode']=='proactive'
    asyncio.run(run())


def test_real_relay_api_sends_completion_without_passive_message_context(tmp_path):
    from test_relay_api import server,completed
    async def run():
        async with server(tmp_path) as (relay,qq,client):
            uploaded=await client.post('/v1/files',files={'file':('generated.png',b'synthetic-image','image/png')})
            assert uploaded.status_code==201
            body={'type':'file','mode':'proactive','target':'alice','file_id':uploaded.json()['file_id']}
            response=await client.post('/v1/messages',json=body,headers={'Idempotency-Key':'completion-1'})
            assert response.status_code==202
            sent=await completed(client,response.json()['request_id'])
            assert sent['state']=='sent'
            assert qq.sent==[('alice',{'msg_type':7,'media':{'file_info':'media-1'}})]
            again=await client.post('/v1/messages',json=body,headers={'Idempotency-Key':'completion-1'})
            assert again.json()['request_id']==sent['request_id'] and len(qq.sent)==1
    asyncio.run(run())


@pytest.mark.parametrize('body_saved',[False,True])
def test_completion_total_budget_does_not_restart_after_interruption(tmp_path,body_saved):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'/image a cat'))
        w.state.set_media_started(101)
        w.state.set_media_candidate(101,'saved-file','generated.png','image/png')
        if body_saved: w.state.set_file_answer(101,'saved-file')
        with w.state.connect() as db:
            db.execute('UPDATE jobs SET created=? WHERE eid=101',(time.time()-3601,))
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads and not s.posts
            assert w.state.stats()['unknown' if body_saved else 'failed']==1
    asyncio.run(run())


def test_known_completion_receipt_is_queried_even_after_task_budget(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'/image a cat'))
        w.state.set_media_started(101)
        w.state.set_media_candidate(101,'saved-file','generated.png','image/png')
        w.state.set_file_answer(101,'saved-file')
        w.state.set_request(101,'request-101')
        with w.state.connect() as db:
            db.execute('UPDATE jobs SET created=? WHERE eid=101',(time.time()-3601,))
        s.outgoing['accepted']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads and not s.posts
            assert w.state.stats()['sent']==1
    asyncio.run(run())
