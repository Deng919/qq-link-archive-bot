import hashlib
import json
import sqlite3

import pytest


def event(platform, account, sender, eid, content):
    return {
        'platform': platform, 'account': account, 'scene': 'c2c', 'sender': sender,
        'event_id': eid, 'content': content, 'timestamp': None, 'received_at': 1700000000,
        'attachments': [],
    }


def test_mapped_qq_and_wechat_events_share_chat_conversation(tmp_path):
    from qq_chat.state import ChatState

    mapping = ({'platform': 'qq', 'account': 'qq-bot', 'scene': 'c2c', 'sender': 'qq-peer', 'logical_user': 'same-user'},
               {'platform': 'wechat', 'account': 'wechat-account', 'scene': 'c2c', 'sender': 'wechat-peer', 'logical_user': 'same-user'})
    state = ChatState(tmp_path / 'chat.sqlite', identity_map=mapping)
    qq = event('qq', 'qq-bot', 'qq-peer', 1, 'QQ消息')
    wx = event('wechat', 'wechat-account', 'wechat-peer', 2, '微信消息')
    state.prepare(qq)
    state.set_answer(1, 'QQ回复')
    state.finish(1, 'sent')
    assert state.history(wx)[-2:] == [{'role': 'user', 'content': 'QQ消息'}, {'role': 'assistant', 'content': 'QQ回复'}]


def test_unmapped_qq_and_wechat_events_keep_separate_conversations(tmp_path):
    from qq_chat.state import ChatState

    state = ChatState(tmp_path / 'chat.sqlite')
    qq = event('qq', 'qq-bot', 'same-id', 1, 'QQ消息')
    wx = event('wechat', 'wechat-account', 'same-id', 2, '微信消息')
    state.prepare(qq)
    state.set_answer(1, 'QQ回复')
    state.finish(1, 'sent')
    assert state.history(wx) == []


def test_unmapped_platforms_isolate_identical_account_and_sender_values(tmp_path):
    from qq_chat.state import ChatState
    state = ChatState(tmp_path / 'chat.sqlite')
    qq = event('qq', 'identical-account', 'identical-peer', 1, 'qq-input')
    wx = event('wechat', 'identical-account', 'identical-peer', 2, 'wx-input')
    state.prepare(qq); state.set_answer(1, 'qq-answer', 'qq-emotion'); state.finish(1, 'sent')
    assert state.history(wx) == []
    assert state.emotion(wx)['summary'] == ''
    state.prepare(wx); state.set_answer(2, 'wx-answer', 'wx-emotion'); state.finish(2, 'sent')
    assert state.history(qq)[-1]['content'] == 'qq-answer'
    assert state.emotion(qq)['summary'] == 'qq-emotion'


def mappings():
    return (
        dict(platform='qq', account='qq-bot', scene='c2c', sender='qq-peer', logical_user='same-user'),
        dict(platform='wechat', account='wechat-account', scene='c2c', sender='wechat-peer', logical_user='same-user'),
    )


def old_qq_hash():
    # Historical recipe, independent of the current conversation implementation.
    return hashlib.sha256(json.dumps(['purpose-chat-v1', 'qq-bot', 'c2c', 'qq-peer'],
                                    ensure_ascii=False).encode()).hexdigest()


def legacy_database(path, pending=False):
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE jobs(eid INTEGER PRIMARY KEY,event TEXT NOT NULL,conversation TEXT NOT NULL,
                body TEXT,ikey TEXT NOT NULL,request_id TEXT,state TEXT NOT NULL DEFAULT 'pending',
                error TEXT NOT NULL DEFAULT '',created REAL NOT NULL);
            CREATE TABLE turns(eid INTEGER PRIMARY KEY,conversation TEXT NOT NULL,
                user TEXT NOT NULL,assistant TEXT NOT NULL,created REAL NOT NULL);
            CREATE TABLE emotions(conversation TEXT PRIMARY KEY,summary TEXT NOT NULL,updated REAL NOT NULL);
        ''')
        db.execute('INSERT INTO meta VALUES(?,?)', ('account', json.dumps('qq-bot')))
        db.execute('INSERT INTO turns VALUES(?,?,?,?,?)', (1, old_qq_hash(), 'old-input', 'old-answer', 1))
        db.execute('INSERT INTO emotions VALUES(?,?,?)', (old_qq_hash(), 'old-emotion', 1))
        if pending:
            e = event('qq', 'qq-bot', 'qq-peer', 2, 'pending-input')
            del e['platform']
            e.update(chat_policy='purpose-v1', chat_input='pending-input')
            db.execute('INSERT INTO jobs(eid,event,conversation,body,ikey,request_id,created) VALUES(?,?,?,?,?,?,?)',
                       (2, json.dumps(e), old_qq_hash(), json.dumps({'content': 'pending-answer'}),
                        'old-key', 'old-request', 2))


@pytest.mark.parametrize('explicit_platform', [False, True])
def test_qq_hash_is_unchanged(explicit_platform):
    from qq_chat.state import conversation
    e = event('qq', 'qq-bot', 'qq-peer', 1, 'hello')
    if not explicit_platform:
        del e['platform']
    assert conversation(e) == old_qq_hash()


@pytest.mark.parametrize('linked', [False, True])
def test_old_turns_emotions_and_pending_survive_linking(tmp_path, linked):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    legacy_database(path, pending=True)
    state = ChatState(path, identity_map=mappings() if linked else ())
    e = event('wechat', 'wechat-account', 'wechat-peer', 3, 'hello') if linked else event('qq', 'qq-bot', 'qq-peer', 3, 'hello')
    assert state.history(e) == [{'role': 'user', 'content': 'old-input'}, {'role': 'assistant', 'content': 'old-answer'}]
    assert state.emotion(e) == {'summary': 'old-emotion', 'updated_at': 1}
    job = state.pending()
    assert (job['conversation'], job['key'], job['request_id'], job['body']) == (
        old_qq_hash(), 'old-key', 'old-request', {'content': 'pending-answer'})
    state.finish(2, 'sent')
    assert state.history(e)[-1]['content'] == 'pending-answer'


def test_minimal_wechat_event_keeps_platform_and_shared_memory_after_restart(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path, identity_map=mappings())
    wx = event('wechat', 'wechat-account', 'wechat-peer', 1, 'wx-input')
    wx.update(logical_user='forged', private_payload='discard-me')
    state.prepare(wx)
    state = ChatState(path, identity_map=tuple(reversed(mappings())))
    saved = state.pending()['event']
    assert saved['platform'] == 'wechat'
    assert 'logical_user' not in saved and 'private_payload' not in saved
    state.set_answer(1, 'wx-answer', 'wx-emotion')
    state.finish(1, 'sent')
    qq = event('qq', 'qq-bot', 'qq-peer', 2, 'qq-input')
    assert state.history(saved) == state.history(qq) != []
    assert state.emotion(qq)['summary'] == 'wx-emotion'


@pytest.mark.parametrize('platform', ['qq', 'wechat'])
def test_each_platform_rejects_changed_account_across_restart(tmp_path, platform):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path)
    state.prepare(event(platform, 'original', 'peer', 1, 'first'))
    state.finish(1, 'skipped')
    state = ChatState(path)
    with pytest.raises(ValueError):
        state.prepare(event(platform, 'replacement', 'peer', 2, 'second'))
    assert state.pending() is None


@pytest.mark.parametrize('wechat_first', [False, True])
def test_legacy_account_migration_allows_different_platform_accounts(tmp_path, wechat_first):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    legacy_database(path)
    state = ChatState(path)
    events = [event('qq', 'qq-bot', 'qq-peer', 2, 'qq'), event('wechat', 'wechat-account', 'wechat-peer', 3, 'wx')]
    if wechat_first:
        events.reverse()
    for e in events:
        state.prepare(e)
        state.finish(e['event_id'], 'skipped')
    state = ChatState(path)
    for i, platform in enumerate(('qq', 'wechat'), 4):
        with pytest.raises(ValueError):
            state.prepare(event(platform, 'replacement', 'peer', i, 'bad'))


def test_unmapped_and_forged_logical_users_are_isolated(tmp_path):
    from qq_chat.state import ChatState
    state = ChatState(tmp_path / 'chat.sqlite', identity_map=mappings())
    qq = event('qq', 'qq-bot', 'qq-peer', 1, 'qq')
    state.prepare(qq); state.set_answer(1, 'answer', 'emotion'); state.finish(1, 'sent')
    for e in (event('wechat', 'wechat-account', 'other-peer', 2, 'wx'),
              event('qq', 'qq-bot', 'other-peer', 2, 'qq'),
              dict(qq, scene='group')):
        e['logical_user'] = 'same-user'
        assert state.history(e) == []
        assert state.emotion(e)['summary'] == ''


def test_wechat_only_logical_group_uses_logical_hash(tmp_path):
    from qq_chat.state import ChatState, conversation
    mapping = mappings()[1:]
    wx = event('wechat', 'wechat-account', 'wechat-peer', 1, 'hello')
    expected = hashlib.sha256(json.dumps(['purpose-chat-v1', 'logical', 'same-user'], ensure_ascii=False).encode()).hexdigest()
    assert conversation(wx, mapping) == expected
    state = ChatState(tmp_path / 'chat.sqlite', identity_map=mapping)
    state.prepare(wx)
    assert state.pending()['conversation'] == expected


def invalid_maps():
    qq, wx = mappings()
    return [
        (qq, dict(qq)),
        (qq, dict(qq, logical_user='other-user')),
        (qq, dict(qq, sender='another-qq-peer')),
        (qq, dict(qq, account='another-qq-bot', logical_user='other-user')),
        (dict(wx, platform='unknown'),),
        (dict(wx, logical_user=' '),),
        (dict(wx, sender=[]),),
        None,
    ]


@pytest.mark.parametrize('mapping', invalid_maps())
def test_invalid_or_conflicting_maps_rejected_by_config_and_state(tmp_path, mapping):
    from qq_chat.config import ChatSettings
    from qq_chat.state import ChatState
    with pytest.raises(ValueError):
        ChatSettings(tmp_path, identity_map=mapping).validate(credentials=False)
    with pytest.raises(ValueError):
        ChatState(tmp_path / 'chat.sqlite', identity_map=mapping)


@pytest.mark.parametrize('change', ['reassign', 'remove', 'anchor'])
def test_restart_rejects_replaced_mapping_without_altering_pending(tmp_path, change):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path, identity_map=mappings())
    state.prepare(event('wechat', 'wechat-account', 'wechat-peer', 1, 'input'))
    state.set_answer(1, 'answer', 'emotion'); state.set_request(1, 'request')
    before = state.pending()
    changed = {
        'reassign': tuple(dict(m, logical_user='other-user') for m in mappings()),
        'remove': (),
        'anchor': (dict(mappings()[0], sender='replacement'), mappings()[1]),
    }[change]
    with pytest.raises(ValueError):
        ChatState(path, identity_map=changed)
    assert ChatState(path, identity_map=mappings()).pending() == before


def test_explicit_link_can_be_added_to_existing_qq_memory(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path)
    state.prepare(event('qq', 'qq-bot', 'qq-peer', 1, 'qq-input'))
    state.set_answer(1, 'qq-answer', 'qq-emotion'); state.finish(1, 'sent')
    state = ChatState(path, identity_map=mappings())
    wx = event('wechat', 'wechat-account', 'wechat-peer', 2, 'wx-input')
    assert state.history(wx)[-1]['content'] == 'qq-answer'
    assert state.emotion(wx)['summary'] == 'qq-emotion'


def test_cannot_add_mapping_that_reanchors_existing_logical_group(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path, identity_map=mappings()[1:])
    state.prepare(event('wechat', 'wechat-account', 'wechat-peer', 1, 'wx'))
    state.set_answer(1, 'answer'); state.finish(1, 'sent')
    with pytest.raises(ValueError):
        ChatState(path, identity_map=mappings())


def test_cannot_link_unmapped_pending_to_different_conversation(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path)
    state.prepare(event('wechat', 'wechat-account', 'wechat-peer', 1, 'wx'))
    state.set_answer(1, 'answer'); before = state.pending()
    with pytest.raises(ValueError):
        ChatState(path, identity_map=mappings())
    assert ChatState(path).pending() == before


def test_mapping_is_copied_from_callers_before_use(tmp_path):
    from qq_chat.state import ChatState
    mapping = mappings()
    state = ChatState(tmp_path / 'chat.sqlite', identity_map=mapping)
    mapping[1]['logical_user'] = 'forged-change'
    state.prepare(event('wechat', 'wechat-account', 'wechat-peer', 1, 'wx'))
    assert state.pending()['conversation'] == old_qq_hash()


def test_mapping_config_roundtrip_and_gui_save_preserve_mapping(tmp_path):
    import tkinter as tk
    from qq_chat.config import ChatSettings, load_settings, save_settings
    from qq_chat.desktop import ChatDesktop
    path = tmp_path / 'settings.json'
    save_settings(path, ChatSettings(tmp_path, identity_map=mappings()))
    assert load_settings(path)[0].identity_map == mappings()
    root = tk.Tk(); root.withdraw()
    app = ChatDesktop(root, path)
    try:
        app.fields['model'].set('synthetic-model')
        app.save()
        saved = load_settings(path)[0]
        assert saved.model == 'synthetic-model'
        assert saved.identity_map == mappings()
        assert not app.runtime.running
        assert not (tmp_path / 'chat.sqlite').exists()
    finally:
        app.close()


def test_explicit_link_does_not_move_or_overwrite_unmapped_wechat_history(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    qq = event('qq', 'qq-bot', 'qq-peer', 1, 'qq-input')
    wx = event('wechat', 'wechat-account', 'wechat-peer', 2, 'wx-input')
    state = ChatState(path)
    for e, answer, memory in ((qq, 'qq-answer', 'qq-emotion'), (wx, 'wx-answer', 'wx-emotion')):
        state.prepare(e); state.set_answer(e['event_id'], answer, memory); state.finish(e['event_id'], 'sent')
    with state.connect() as db:
        before_turns = [tuple(row) for row in db.execute('SELECT * FROM turns ORDER BY eid')]
        before_emotions = [tuple(row) for row in db.execute('SELECT * FROM emotions ORDER BY conversation')]
    state = ChatState(path, identity_map=mappings())
    assert state.history(wx)[-1]['content'] == 'qq-answer'
    assert state.emotion(wx)['summary'] == 'qq-emotion'
    with state.connect() as db:
        assert [tuple(row) for row in db.execute('SELECT * FROM turns ORDER BY eid')] == before_turns
        assert [tuple(row) for row in db.execute('SELECT * FROM emotions ORDER BY conversation')] == before_emotions


@pytest.mark.parametrize('platform', ['qq', 'wechat'])
def test_mapping_account_is_binding_before_first_event(tmp_path, platform):
    from qq_chat.state import ChatState
    state = ChatState(tmp_path / 'chat.sqlite', identity_map=mappings())
    with pytest.raises(ValueError):
        state.prepare(event(platform, 'unconfigured-account', 'peer', 1, 'hello'))
    assert state.pending() is None


def test_legacy_account_cannot_be_replaced_in_new_mapping(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    legacy_database(path)
    with pytest.raises(ValueError):
        ChatState(path, identity_map=(dict(mappings()[0], account='replacement'),))


def test_stale_state_handle_cannot_write_after_mapping_changes(tmp_path):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    stale = ChatState(path)
    current = ChatState(path, identity_map=mappings())
    with pytest.raises(ValueError):
        stale.prepare(event('wechat', 'wechat-account', 'wechat-peer', 1, 'hello'))
    assert current.pending() is None


@pytest.mark.parametrize('platform', [None, '', 'unknown'])
def test_invalid_platform_does_not_change_state(tmp_path, platform):
    from qq_chat.state import ChatState
    state = ChatState(tmp_path / 'chat.sqlite')
    with pytest.raises(ValueError):
        state.prepare(event(platform, 'account', 'peer', 1, 'hello'))
    assert state.pending() is None


def test_shared_anchor_controls_image_results_and_explicit_memory_clear(tmp_path):
    from qq_chat.state import ChatState
    state = ChatState(tmp_path / 'chat.sqlite', identity_map=mappings())
    qq = event('qq', 'qq-bot', 'qq-peer', 1, 'qq-input')
    wx = event('wechat', 'wechat-account', 'wechat-peer', 2, '/image synthetic cat')
    state.prepare(qq); state.set_answer(1, 'qq-answer', 'qq-emotion'); state.finish(1, 'sent')
    state.prepare(wx); state.finish(2, 'failed')
    assert state.image_results(qq) == [{'state': 'failed'}]
    wx.update(event_id=3, content='清除情感记忆')
    state.prepare(wx); state.set_answer(3, 'cleared'); state.finish(3, 'sent')
    assert state.history(qq) == []
    assert state.emotion(qq)['summary'] == ''


def test_invalid_mapping_load_and_save_do_not_overwrite_settings(tmp_path):
    from qq_chat.config import ChatSettings, load_settings, save_settings
    path = tmp_path / 'settings.json'
    save_settings(path, ChatSettings(tmp_path, identity_map=mappings()))
    before = path.read_bytes()
    duplicate = (mappings()[0], mappings()[0])
    with pytest.raises(ValueError):
        save_settings(path, ChatSettings(tmp_path, identity_map=duplicate))
    assert path.read_bytes() == before
    data = json.loads(before)
    data['identity_map'] = list(duplicate)
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        load_settings(path)


@pytest.mark.parametrize('platform', ['qq', 'wechat', None])
def test_proactive_file_body_routes_wechat_and_preserves_qq_body(tmp_path, platform):
    from qq_chat.state import ChatState
    path = tmp_path / 'chat.sqlite'
    state = ChatState(path)
    state.initialize('http://127.0.0.1:17860', 0, 'synthetic-stream')
    e = event(platform, 'synthetic-bot', 'synthetic-peer', 1, '/image synthetic cat')
    if platform is None:
        del e['platform']
    state.prepare(e)
    state.set_file_answer(1, 'synthetic-file')
    expected = {'type': 'file', 'file_id': 'synthetic-file', 'mode': 'proactive',
                'target': 'synthetic-peer', 'stream_id': 'synthetic-stream'}
    if platform == 'wechat':
        expected['platform'] = 'wechat'
    assert state.pending()['body'] == expected
    assert ChatState(path).pending()['body'] == expected
