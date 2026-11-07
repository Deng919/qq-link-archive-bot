import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import replace
import time
import json

from aiohttp import web
import pytest


def message(eid=101, content='/chat 你好', sender='alice', age=0):
    return dict(event_id=eid,account='bot',scene='c2c',sender=sender,content=content,
                timestamp=None,received_at=time.time()-age,attachments=[])


async def until(predicate,seconds=4):
    async with asyncio.timeout(seconds):
        while not predicate(): await asyncio.sleep(.01)


class Servers:
    def __init__(self):
        self.events=[]; self.ai_calls=[]; self.posts=[]; self.outgoing={}
        self.ai_status=200; self.answer='你好！'; self.send_state='sent'
        self.memory=None; self.raw_answer=False
        self.requested_image=None
        self.drop_post=False; self.hold_ai=False; self.gap=False; self.gap_sent=False
        self.image_calls=[]; self.image_status=200; self.image_data=b'\x89PNG\r\n\x1a\nfake-png'
        self.image_raw=None; self.drop_image=False
        self.image_delay=0
        self.uploads=[]; self.upload_status=201; self.drop_upload=False; self.bad_upload=False
        self.latest=100; self.reply_seconds=240; self.send_status=202; self.stream_id='source-a'

    async def status(self,request):
        assert request.headers['Authorization']=='Bearer '+'r'*32
        return web.json_response(dict(qq='online',latest_cursor=self.latest,oldest_cursor=0,
                                     recovery_gap=False,queued_messages=0,reply_seconds=self.reply_seconds,stream_id=self.stream_id))

    async def receive(self,request):
        after=int(request.query['after'])
        if self.gap and not self.gap_sent:
            self.gap_sent=True
            return web.json_response({'error':'cursor_expired','oldest_cursor':100},status=410)
        await asyncio.sleep(.02)
        events=[e for e in self.events if e['event_id']>after]
        return web.json_response({'events':events,'next_cursor':events[-1]['event_id'] if events else after})

    async def ai(self,request):
        assert request.headers['Authorization']=='Bearer fake-ai-key'
        self.ai_calls.append(await request.json())
        if self.hold_ai:
            await asyncio.sleep(.4)
        if self.ai_status!=200: return web.json_response({'error':'do not log secret or message'},status=self.ai_status)
        content=self.answer if self.raw_answer else json.dumps({'reply':self.answer,'emotional_memory':self.memory,
                                                               'image_prompt':self.requested_image},ensure_ascii=False)
        return web.json_response({'choices':[{'message':{'role':'assistant','content':content}}]})

    async def image(self,request):
        self.image_calls.append(await request.json())
        if self.image_delay: await asyncio.sleep(self.image_delay)
        if self.drop_image:
            request.transport.close()
            return web.Response()
        if self.image_raw is not None: return web.Response(text=self.image_raw,content_type='application/json')
        if self.image_status!=200: return web.json_response({'error':'image unavailable'},status=self.image_status)
        encoded=base64.b64encode(self.image_data).decode('ascii')
        return web.json_response({'data':[{'b64_json':encoded}]})

    async def upload(self,request):
        reader=await request.multipart(); field=await reader.next()
        data=await field.read()
        self.uploads.append((field.filename,field.headers.get('Content-Type'),data))
        if self.drop_upload:
            request.transport.close()
            return web.Response()
        if self.upload_status!=201: return web.json_response({'error':'upload failed'},status=self.upload_status)
        if self.bad_upload: return web.json_response({'state':'ready'},status=201)
        return web.json_response({'file_id':'generated-file-1','size':len(data),'state':'ready'},status=201)

    async def send(self,request):
        body=await request.json(); key=request.headers['Idempotency-Key']
        self.posts.append((key,body))
        if self.send_status!=202:
            return web.json_response({'error':'target_not_allowed'},status=self.send_status)
        row=self.outgoing.setdefault(key,dict(request_id='request-'+str(body.get('reply_to',101+len(self.outgoing))),state=self.send_state))
        if self.drop_post:
            self.drop_post=False; request.transport.close()
            return web.Response()
        return web.json_response(row,status=202)

    async def query(self,request):
        row=next(r for r in self.outgoing.values() if r['request_id']==request.match_info['rid'])
        return web.json_response(row)


@asynccontextmanager
async def harness(tmp_path, server=None, seed=None):
    from qq_chat.config import ChatSettings
    from qq_chat.worker import ChatWorker
    server=server or Servers(); app=web.Application()
    app.add_routes([web.get('/v1/status',server.status),web.get('/v1/events',server.receive),
                    web.post('/v1/messages',server.send),web.get('/v1/messages/{rid}',server.query),
                    web.post('/v1/files',server.upload),
                    web.post('/ai/v1/images/generations',server.image),
                    web.post('/ai/v1/chat/completions',server.ai)])
    runner=web.AppRunner(app,shutdown_timeout=.1); await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',0); await site.start()
    port=site._server.sockets[0].getsockname()[1]
    settings=ChatSettings(tmp_path,relay_url=f'http://127.0.0.1:{port}',relay_key='r'*32,
                          ai_url=f'http://127.0.0.1:{port}/ai/v1',ai_key='fake-ai-key')
    notices=[]; worker=ChatWorker(settings,lambda k,v:notices.append((k,v)))
    if seed: seed(server,worker)
    task=asyncio.create_task(worker.run())
    try:
        # Windows CA loading can take several seconds for the two real clients.
        await until(lambda:worker.state.cursor is not None or task.done(),seconds=15)
        if task.done(): await task
        yield server,worker,notices,task
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass
        await runner.cleanup()


def test_chat_http_pipeline_skips_old_messages_and_preserves_user_context(tmp_path):
    async def run():
        server=Servers(); server.events=[message(1,'旧消息')]
        async with harness(tmp_path,server) as (s,w,notices,task):
            s.events.append(message()); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls)==1 and s.posts[0][1]=={'type':'text','reply_to':101,'content':'你好！','stream_id':'source-a'}
            assert s.ai_calls[0]['messages'][-1]=={'role':'user','content':'你好'}
            s.events.append(message(102,'/chat 继续')); await until(lambda:w.state.cursor==102)
            assert s.ai_calls[1]['messages'][-3:]==[
                {'role':'user','content':'你好'},{'role':'assistant','content':'你好！'},
                {'role':'user','content':'继续'}]
            s.events.append(message(103,'/chat 新用户',sender='bob')); await until(lambda:w.state.cursor==103)
            assert len(s.ai_calls[2]['messages'])==2
            assert w.state.stats()['sent']==3
    asyncio.run(run())


def test_chat_reuses_same_answer_and_idempotency_key_after_lost_receipt(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.drop_post=True; s.events.append(message())
            await until(lambda:w.state.cursor==101,seconds=6)
            assert len(s.ai_calls)==1 and len(s.posts)==2
            assert s.posts[0]==s.posts[1]
            assert w.state.stats()['sent']==1
    asyncio.run(run())


@pytest.mark.parametrize('content,age,answer,expected',[
    ('',0,'ok','sent'),('x'*8001,0,'ok','failed'),('过期',300,'ok','skipped'),
    ('正常',0,'','failed'),('正常',0,'x'*16001,'failed')],
    ids=['attachment-only','long-input','expired','empty-answer','long-answer'])
def test_chat_bad_inputs_do_not_block_later_messages(tmp_path,content,age,answer,expected):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.answer=answer; s.events.append(message(content='/chat '+content,age=age))
            await until(lambda:w.state.cursor==101)
            assert w.state.stats()[expected]==1 and len(s.posts)==(1 if expected=='sent' else 0)
            s.answer='第二条成功'; s.events.append(message(102,'/chat 下一条'))
            await until(lambda:w.state.cursor==102)
            assert w.state.stats()['sent']==(2 if expected=='sent' else 1)
    asyncio.run(run())


def test_chat_ai_auth_failure_pauses_without_logging_secrets(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.ai_status=401; s.events.append(message())
            await until(task.done)
            assert not s.posts and w.state.cursor==100
            assert len(s.ai_calls)==1
            assert any(k=='error' and '401' in v for k,v in notices)
            assert 'fake-ai-key' not in str(notices) and '你好' not in str(notices)
    asyncio.run(run())


def test_chat_unknown_is_not_retried_or_added_to_history(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.send_state='unknown'; s.events.append(message())
            await until(lambda:w.state.cursor==101)
            assert len(s.posts)==1 and w.state.history(message())==[]
            assert w.state.stats()['unknown']==1
    asyncio.run(run())


def test_chat_cancel_during_ai_keeps_pending_event_for_restart(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.hold_ai=True; s.events.append(message())
            await until(lambda:len(s.ai_calls)==1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            assert w.state.cursor==100 and w.state.pending()['event']['content']=='/chat 你好'
            assert not s.posts
    asyncio.run(run())


def test_chat_revoked_target_does_not_pause_other_messages(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.send_status=403; s.events.append(message())
            await until(lambda:w.state.cursor==101 or task.done())
            assert w.state.cursor==101 and w.state.stats()['failed']==1
            assert not task.done()
            s.send_status=202; s.events.append(message(102,'/chat 另一个用户',sender='bob'))
            await until(lambda:w.state.cursor==102)
            assert w.state.stats()['sent']==1
    asyncio.run(run())


def test_chat_restart_queries_existing_request_without_regenerating_answer(tmp_path):
    async def run():
        from qq_chat.worker import ChatWorker
        async with harness(tmp_path) as (s,w,notices,task):
            s.send_state='queued'; s.events.append(message())
            await until(lambda:w.state.pending() and w.state.pending()['request_id'])
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            for row in s.outgoing.values(): row['state']='sent'
            resumed=ChatWorker(w.settings,lambda k,v:notices.append((k,v)))
            resumed_task=asyncio.create_task(resumed.run())
            try:
                await until(lambda:resumed.state.cursor==101,seconds=15)
                assert len(s.ai_calls)==1 and len(s.posts)==1
                assert resumed.state.stats()['sent']==1
            finally:
                resumed_task.cancel()
                with pytest.raises(asyncio.CancelledError): await resumed_task
    asyncio.run(run())


def test_chat_expired_cursor_records_gap_and_continues(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.gap=True
            await until(lambda:s.gap_sent)
            s.events.append(message())
            await until(lambda:w.state.cursor==101)
            assert w.state.stats()['sent']==1
            assert any(k=='log' and '缺口' in v for k,v in notices)
    asyncio.run(run())


def test_chat_replaced_stream_never_sends_saved_private_answer(tmp_path):
    async def run():
        from qq_chat.worker import ChatWorker
        async with harness(tmp_path) as (s,w,notices,task):
            w.state.prepare(message()); w.state.set_answer(101,'Alice private answer')
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            s.stream_id='different-source'; s.latest=101; s.events=[message(sender='bob')]
            resumed=ChatWorker(w.settings,lambda k,v:notices.append((k,v)))
            async with asyncio.timeout(15): await resumed.run()
            assert not s.posts and not s.ai_calls
            assert resumed.state.cursor==100
            assert any(k=='error' for k,v in notices)
    asyncio.run(run())
