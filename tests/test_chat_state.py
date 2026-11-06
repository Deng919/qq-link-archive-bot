from dataclasses import replace
import json
import time

import pytest


def event(eid=1, sender='alice', account='bot'):
    return dict(event_id=eid, account=account, scene='c2c', sender=sender,
                content='/chat 你好', timestamp=None, received_at=time.time(), attachments=[])


def test_chat_settings_reject_remote_relay_and_unsafe_secret(tmp_path):
    from qq_chat.config import ChatSettings
    s = ChatSettings(tmp_path, relay_key='r'*32, ai_key='secret')
    s.validate()
    for values in ({'relay_url':'http://example.org:17860'}, {'ai_url':'http://example.org/v1'},
                   {'ai_key':'secret\n'}, {'relay_url':'http://user:pass@127.0.0.1'},
                   {'ai_url':'https://example.org/v1?key=secret'}):
        with pytest.raises(ValueError): replace(s, **values).validate()


def test_chat_preferences_keep_keys_encrypted_and_optional(tmp_path):
    from qq_chat.config import ChatSettings, load_settings, save_settings
    s = ChatSettings(tmp_path, relay_key='r'*32, ai_key='private-ai-key')
    p = tmp_path/'settings.json'
    save_settings(p,s,True)
    text = p.read_text(encoding='utf-8')
    assert 'private-ai-key' not in text and 'r'*32 not in text
    loaded, remember = load_settings(p)
    assert loaded == s and remember
    save_settings(p,s,False)
    loaded, remember = load_settings(p)
    assert not remember and not loaded.ai_key and not loaded.relay_key


def test_chat_state_recovers_exact_reply_and_commits_history_once(tmp_path):
    from qq_chat.state import ChatState
    p = tmp_path/'chat.sqlite'
    s = ChatState(p)
    s.initialize('http://127.0.0.1:17860',0)
    s.prepare(event())
    s.set_answer(1,'你好！')
    before = s.pending()
    s = ChatState(p)
    assert s.pending()['body'] == before['body']
    assert s.pending()['key'] == before['key']
    s.set_request(1,'request-1')
    s.finish(1,'sent')
    s.finish(1,'sent')
    assert s.cursor == 1
    assert s.pending() is None
    assert s.history(event()) == [{'role':'user','content':'你好'}, {'role':'assistant','content':'你好！'}]
    assert s.history(event(sender='bob')) == []
    assert s.history(event(account='other')) == []
    assert s.stats()['sent'] == 1


def test_chat_state_bounds_context_and_rejects_changed_source(tmp_path):
    from qq_chat.state import ChatState
    s = ChatState(tmp_path/'chat.sqlite')
    s.initialize('http://127.0.0.1:17860',0)
    for i in range(1,15):
        e = dict(event(i), content='/chat '+'u'*2000)
        s.prepare(e); s.set_answer(i,'a'*2000); s.finish(i,'sent')
    history = s.history(event())
    assert len(history) <= 20
    assert sum(len(m['content']) for m in history) <= 24000
    assert all(history[i]['role'] == ('user' if i%2==0 else 'assistant') for i in range(len(history)))
    with pytest.raises(ValueError): s.initialize('http://127.0.0.1:17861',14)
    with pytest.raises(ValueError): s.prepare(event(15,account='different'))


def test_chat_state_initial_cursor_and_failed_reply_not_in_history(tmp_path):
    from qq_chat.state import ChatState
    s = ChatState(tmp_path/'chat.sqlite')
    assert s.cursor is None
    s.initialize('http://127.0.0.1:17860',55)
    assert s.cursor == 55
    s.prepare(event(56)); s.set_answer(56,'未确认'); s.finish(56,'unknown','delivery_unknown')
    assert s.cursor == 56 and s.history(event()) == []
    assert s.stats()['unknown'] == 1


def test_chat_state_rejects_same_url_replaced_stream_and_pins_send_body(tmp_path):
    from qq_chat.state import ChatState
    s=ChatState(tmp_path/'chat.sqlite')
    s.initialize('http://127.0.0.1:17860',0,'source-a')
    s.prepare(event()); s.set_answer(1,'私密回答')
    assert s.pending()['body']['stream_id']=='source-a'
    with pytest.raises(ValueError): s.initialize('http://127.0.0.1:17860',100,'source-b')
