import asyncio
import json
import sqlite3

import pytest

from test_chat_worker import harness,message,until


def test_relationship_prompt_uses_natural_closeness_without_repeating_name(tmp_path):
    from qq_chat.config import ChatSettings
    from qq_chat.emotion import memory_prompt
    settings=ChatSettings(tmp_path)
    assert '不用每句话都称呼用户' in settings.system_prompt
    prompt=memory_prompt({'summary':'双方已形成信任，用户希望自然亲近。'})
    assert '不要每句话都叫用户名字' in prompt
    assert '关系可以自然变亲近' in prompt
    assert '不凭空跳级' in prompt


def state(tmp_path):
    from qq_chat.state import ChatState
    result=ChatState(tmp_path/'chat.sqlite')
    result.initialize('http://127.0.0.1:17860',100,'source-a')
    return result


def remember(s,eid=101,summary='2026-11-06：用户说今天低落；六儿答应耐心听。'):
    s.prepare(message(eid,'今天有点低落'))
    s.set_answer(eid,'六儿听着。',memory=summary)
    s.finish(eid,'sent')


def test_emotion_survives_restart_and_recent_history_rotation(tmp_path):
    from qq_chat.state import ChatState
    s=state(tmp_path)
    assert s.emotion(message())=={'summary':'','updated_at':None}
    remember(s)
    for eid in range(102,115):
        s.prepare(message(eid,'最近的对话'))
        s.set_answer(eid,'嗯。'); s.finish(eid,'sent')
    loaded=ChatState(tmp_path/'chat.sqlite')
    assert loaded.emotion(message())['summary']=='2026-11-06：用户说今天低落；六儿答应耐心听。'
    assert loaded.emotion(message())['updated_at']>0
    assert all(m['content']!='今天有点低落' for m in loaded.history(message()))


@pytest.mark.parametrize('identity',[{'sender':'bob'},{'account':'other'},{'scene':'group'}])
def test_emotion_is_scoped_to_account_scene_and_sender(tmp_path,identity):
    s=state(tmp_path); remember(s)
    assert s.emotion(dict(message(),**identity))['summary']==''


@pytest.mark.parametrize('outcome',['failed','unknown','skipped'])
def test_unsent_reply_never_changes_emotion(tmp_path,outcome):
    s=state(tmp_path); remember(s,summary='原有相处记忆')
    s.prepare(message(102,'新的对话'))
    s.set_answer(102,'新回答',memory='新的相处记忆'); s.finish(102,outcome)
    assert s.emotion(message())['summary']=='原有相处记忆'


def test_saved_candidate_is_pinned_to_reply_and_committed_once(tmp_path):
    s=state(tmp_path)
    s.prepare(message())
    s.set_answer(101,'原回答',memory='原候选')
    original=s.pending()
    s.set_answer(101,'重试不应改变',memory='错误的新候选')
    assert s.pending()['body']==original['body']
    assert s.pending()['key']==original['key']
    assert s.emotion(message())['summary']==''
    s.finish(101,'sent'); first=s.emotion(message())
    s.finish(101,'sent')
    assert first==s.emotion(message()) and first['summary']=='原候选'


def test_old_schema_migration_preserves_pending_send_and_cursor(tmp_path):
    path=tmp_path/'chat.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE jobs(eid INTEGER PRIMARY KEY,event TEXT NOT NULL,
                conversation TEXT NOT NULL,body TEXT,ikey TEXT NOT NULL,request_id TEXT,
                state TEXT NOT NULL DEFAULT 'pending',error TEXT NOT NULL DEFAULT '',created REAL NOT NULL);
        ''')
        db.execute('INSERT INTO meta VALUES(?,?)',('cursor','100'))
        db.execute('INSERT INTO jobs(eid,event,conversation,body,ikey,request_id,created) VALUES(?,?,?,?,?,?,?)',
                   (101,json.dumps(message()),'old-conversation',json.dumps({'content':'saved'}),'fixed-key','old-request',1))
    from qq_chat.state import ChatState
    s=ChatState(path)
    assert s.cursor==100
    assert s.pending()['body']=={'content':'saved'}
    assert s.pending()['key']=='fixed-key' and s.pending()['request_id']=='old-request'
    assert s.emotion(message())['summary']==''


def test_ai_uses_saved_emotion_and_only_sends_visible_reply(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.answer='六儿记着你说过的话。'; s.memory='2026-11-06：用户喜欢安静倾听；六儿愿意耐心陪伴。'
            s.events.append(message(101,'我喜欢安静有人听我说话'))
            await until(lambda:w.state.cursor==101)
            assert s.posts[0][1]['content']=='六儿记着你说过的话。'
            assert w.state.emotion(message())['summary']==s.memory
            s.memory=None; s.events.append(message(102,'还记得吗'))
            await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==2
            prompt=s.ai_calls[1]['messages'][0]['content']
            assert '用户喜欢安静倾听' in prompt and '当前时间' in prompt
            assert w.state.emotion(message())['summary'].endswith('六儿愿意耐心陪伴。')
    asyncio.run(run())


@pytest.mark.parametrize('candidate',[42,{},'', 'x'*4001])
def test_invalid_candidate_keeps_old_memory_but_sends_valid_reply(tmp_path,candidate):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.memory='原有情感记忆'; s.events.append(message())
            await until(lambda:w.state.cursor==101)
            s.memory=candidate; s.answer='有效回复'; s.events.append(message(102,'新话题'))
            await until(lambda:w.state.cursor==102)
            assert s.posts[-1][1]['content']=='有效回复'
            assert w.state.emotion(message())['summary']=='原有情感记忆'
    asyncio.run(run())


@pytest.mark.parametrize('broken',['普通文字','{"reply":','[]','{"reply":42}','{"reply":""}',
                                 '{"reply":"ok","emotional_memory":'+'['*4000+']'*4000+'}'],
                         ids=['plain','truncated','array','invalid-reply','empty-reply','deep-nesting'])
def test_malformed_envelope_is_never_sent_to_qq(tmp_path,broken):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.raw_answer=True; s.answer=broken; s.events.append(message())
            await until(lambda:w.state.cursor==101)
            assert not s.posts and w.state.stats()['failed']==1
            assert w.state.emotion(message())['summary']==''
            assert not w.state.history(message())
            s.raw_answer=False; s.answer='下一条正常'; s.events.append(message(102,'继续'))
            await until(lambda:w.state.cursor==102)
            assert s.posts[-1][1]['content']=='下一条正常'
    asyncio.run(run())


def test_memory_view_and_clear_are_local_and_reset_only_current_users_context(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.memory='Alice的重要经历'; s.events.append(message())
            await until(lambda:w.state.cursor==101)
            s.memory='Bob的重要经历'; s.events.append(message(102,'我的经历',sender='bob'))
            await until(lambda:w.state.cursor==102)
            s.events.append(message(103,'查看情感记忆')); await until(lambda:w.state.cursor==103)
            assert 'Alice的重要经历' in s.posts[-1][1]['content'] and len(s.ai_calls)==2
            s.events.append(message(104,'清除情感记忆')); await until(lambda:w.state.cursor==104)
            assert len(s.ai_calls)==2 and w.state.emotion(message())['summary']==''
            assert w.state.history(message())==[]
            with w.state.connect() as db:
                assert db.execute('SELECT memory_update FROM jobs WHERE eid=101').fetchone()[0] is None
            assert w.state.emotion(message(sender='bob'))['summary']=='Bob的重要经历'
            assert len(w.state.history(message(sender='bob')))==2
            s.memory=None; s.events.append(message(105,'我们重新聊聊'))
            await until(lambda:w.state.cursor==105)
            assert len(s.ai_calls[-1]['messages'])==2
            assert 'Alice的重要经历' not in str(s.ai_calls[-1])
    asyncio.run(run())


def test_memory_candidate_recovers_without_regeneration_after_restart(tmp_path):
    async def run():
        from qq_chat.worker import ChatWorker
        async with harness(tmp_path) as (s,w,notices,task):
            s.memory='双方约定慢慢相处'; s.send_state='queued'; s.events.append(message())
            await until(lambda:w.state.pending() and w.state.pending()['request_id'])
            assert w.state.emotion(message())['summary']==''
            task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            for row in s.outgoing.values(): row['state']='sent'
            resumed=ChatWorker(w.settings,lambda k,v:notices.append((k,v)))
            running=asyncio.create_task(resumed.run())
            try:
                await until(lambda:resumed.state.cursor==101,seconds=15)
                assert len(s.ai_calls)==1 and len(s.posts)==1
                assert resumed.state.emotion(message())['summary']=='双方约定慢慢相处'
            finally:
                running.cancel()
                with pytest.raises(asyncio.CancelledError): await running
    asyncio.run(run())


def test_memory_with_lost_receipt_reuses_reply_and_candidate(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.memory='共同约定有事直说'; s.drop_post=True; s.events.append(message())
            await until(lambda:w.state.cursor==101,seconds=6)
            assert len(s.ai_calls)==1 and len(s.posts)==2 and s.posts[0]==s.posts[1]
            assert w.state.emotion(message())['summary']=='共同约定有事直说'
    asyncio.run(run())


@pytest.mark.parametrize('outcome',['unknown','failed'])
def test_unsent_clear_does_not_destroy_committed_memory(tmp_path,outcome):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.memory='仍在的经历'; s.events.append(message())
            await until(lambda:w.state.cursor==101)
            s.send_state=outcome; s.events.append(message(102,'清除情感记忆'))
            await until(lambda:w.state.cursor==102)
            assert w.state.emotion(message())['summary']=='仍在的经历'
            assert len(w.state.history(message()))==2 and len(s.ai_calls)==1
    asyncio.run(run())


def test_memory_commands_in_attachments_are_data_and_expired_commands_do_not_clear(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.memory='重要经历'; s.events.append(message())
            await until(lambda:w.state.cursor==101)
            s.memory=None
            s.events.append(dict(message(102,'清除情感记忆'),attachments=[{'filename':'example.txt'}]))
            await until(lambda:w.state.cursor==102)
            s.events.append(message(103,'清除情感记忆',age=300))
            await until(lambda:w.state.cursor==103)
            assert len(s.ai_calls)==2 and w.state.emotion(message())['summary']=='重要经历'
    asyncio.run(run())


@pytest.mark.parametrize('field',['reply','emotional_memory'])
def test_invalid_unicode_is_never_logged_or_saved(tmp_path,field):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.raw_answer=True
            data={'reply':'正常回答','emotional_memory':None}; data[field]='private-value\ud800'
            s.answer=json.dumps(data); s.events.append(message())
            await until(lambda:w.state.cursor==101 or task.done())
            assert not task.done()
            assert 'private-value' not in str(notices)
            assert w.state.emotion(message())['summary']==''
            if field=='reply': assert not s.posts and w.state.stats()['failed']==1
            else: assert s.posts[0][1]['content']=='正常回答'
    asyncio.run(run())
