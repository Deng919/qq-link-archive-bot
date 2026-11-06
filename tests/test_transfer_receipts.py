import asyncio
import json
import pytest
from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content',['','   '])
def test_blank_message_without_attachments_has_no_receipt_or_ai_history(tmp_path,content):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,content)); await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and not s.posts and w.state.history(message())==[]
            assert w.state.stats()['skipped']==1
    asyncio.run(run())


def test_attachment_metadata_reaches_ai_without_urls_or_raw_payload(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            event=dict(message(101,'看看这是什么资料'),attachments=[{
                'filename':'notes.pdf','content_type':'application/pdf','size':321,
                'url':'https://example.org/file?token=private','file_id':'private-file-id',
                'raw':{'private':'payload'}}],raw={'private':'platform-payload'})
            s.events.append(event); await until(lambda:w.state.cursor==101)
            assert len(s.ai_calls)==1 and len(s.posts)==1
            text=s.ai_calls[0]['messages'][-1]['content']
            assert '看看这是什么资料' in text and 'notes.pdf' in text and '321' in text
            assert all(value not in text for value in ('token=private','private-file-id','platform-payload','payload'))
            assert 'token=private' in event['attachments'][0]['url']
    asyncio.run(run())


def test_expired_message_skips_ai_but_next_plain_message_replies(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.extend([message(101,'旧资料',age=300),message(102,'测试一下')])
            await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==1 and len(s.posts)==1
            assert s.posts[0][1]['reply_to']==102 and w.state.stats()['skipped']==1
    asyncio.run(run())


@pytest.mark.parametrize('generated,submitted,terminal',[
    (False,False,'skipped'),(True,False,'unknown'),(True,True,'sent')])
def test_legacy_receipt_is_never_regenerated_or_resubmitted(tmp_path,generated,submitted,terminal):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'普通收件文字'))
        with w.state.connect() as db:
            old=json.loads(db.execute('SELECT event FROM jobs WHERE eid=101').fetchone()[0])
            old.pop('chat_policy',None); old.update(chat_input=None,chat_receipt=True)
            db.execute('UPDATE jobs SET event=? WHERE eid=101',(json.dumps(old),))
        if generated: w.state.set_answer(101,'收到，信息已保存在中转，供业务模块读取。')
        if submitted:
            w.state.set_request(101,'request-101')
            s.outgoing['accepted']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.ai_calls and not s.posts
            assert w.state.stats()[terminal]==1 and w.state.history(message())==[]
    asyncio.run(run())
