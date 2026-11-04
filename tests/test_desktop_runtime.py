import asyncio
from dataclasses import replace
import json
import os
import time

import pytest


def wait_until(predicate, timeout=3):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError('background operation did not finish')


def settings(tmp_path):
    from qq_link_archive.config import Settings
    return Settings(tmp_path / 'archive.sqlite', 'app', 'never-persist-me')


def test_public_preferences_survive_restart_without_plaintext_secrets(tmp_path):
    from qq_link_archive.desktop_config import load_preferences, save_preferences
    config = tmp_path / 'desktop.json'
    saved = replace(settings(tmp_path), ai_base_url='http://127.0.0.1:8899/v1', ai_model='model', ai_key='private-ai-key')
    save_preferences(config, saved, False)
    text = config.read_text(encoding='utf-8')
    assert 'never-persist-me' not in text and 'private-ai-key' not in text
    restored, remember = load_preferences(config)
    assert restored.app_id == 'app' and restored.ai_model == 'model'
    assert restored.db_path == saved.db_path
    assert restored.app_secret == restored.ai_key == ''
    assert remember is False


@pytest.mark.skipif(os.name != 'nt', reason='Windows DPAPI')
def test_windows_protected_credentials_roundtrip_and_uncheck_clears(tmp_path):
    from qq_link_archive.desktop_config import load_preferences, save_preferences
    config = tmp_path / 'desktop.json'
    original = settings(tmp_path)
    save_preferences(config, original, True)
    assert original.app_secret not in config.read_text(encoding='utf-8')
    restored, remember = load_preferences(config)
    assert remember and restored.app_secret == original.app_secret
    save_preferences(config, original, False)
    cleared, remember = load_preferences(config)
    assert not remember and not cleared.app_secret
    assert 'protected_secrets' not in json.loads(config.read_text(encoding='utf-8'))


def test_malformed_preferences_raise_safe_read_error(tmp_path):
    from qq_link_archive.desktop_config import load_preferences
    config = tmp_path / 'bad.json'
    config.write_text('private junk', encoding='utf-8')
    with pytest.raises(ValueError) as error:
        load_preferences(config)
    assert 'private junk' not in str(error.value)


def test_runtime_pairing_stop_restart_and_no_overlapping_runner(tmp_path):
    from qq_link_archive.desktop_runtime import DesktopRuntime
    class QQ:
        closed = 0
        def __init__(self, *a):
            pass
        async def close(self):
            QQ.closed += 1
    class Gateway:
        def __init__(self, qq, bot, on_status=None):
            self.callback = on_status
        async def run(self):
            self.callback('online', '')
            await asyncio.Event().wait()
    runtime = DesktopRuntime(qq_factory=QQ, gateway_factory=Gateway)
    runtime.start(settings(tmp_path), pair=True)
    wait_until(lambda: runtime.pairing_command != '')
    assert runtime.pairing_command.startswith('绑定 ')
    with pytest.raises(RuntimeError):
        runtime.start(settings(tmp_path))
    runtime.request_pairing()
    runtime.stop()
    wait_until(lambda: not runtime.running)
    assert runtime.pairing_command == '' and QQ.closed == 1
    events = runtime.drain()
    assert any(e == ('status', 'online') for e in events)
    runtime.start(settings(tmp_path), pair=True)
    runtime.stop()  # stop even before the async loop has initialized
    wait_until(lambda: not runtime.running)
    assert QQ.closed == 2


def test_runtime_failure_reports_safe_error_and_becomes_restartable(tmp_path):
    from qq_link_archive.desktop_runtime import DesktopRuntime
    from qq_link_archive.qq import QQError
    class QQ:
        def __init__(self, *a):
            pass
        async def close(self):
            pass
    class Broken:
        def __init__(self, *a, **k):
            pass
        async def run(self):
            raise QQError(401, 123)
    runtime = DesktopRuntime(qq_factory=QQ, gateway_factory=Broken)
    runtime.start(settings(tmp_path), pair=True)
    wait_until(lambda: not runtime.running)
    events = runtime.drain()
    assert any(kind == 'error' and '401' in value for kind, value in events)
    assert all('never-persist-me' not in value for _, value in events)


def test_pairing_command_is_hidden_after_consumption(tmp_path):
    from qq_link_archive.desktop_runtime import DesktopRuntime
    class QQ:
        def __init__(self, *a):
            pass
        async def close(self):
            pass
    class ConsumingGateway:
        def __init__(self, qq, bot, on_status=None):
            self.bot = bot
        async def run(self):
            self.bot.pairing.consume(self.bot.pairing.code)
            await asyncio.Event().wait()
    runtime = DesktopRuntime(qq_factory=QQ, gateway_factory=ConsumingGateway)
    runtime.start(settings(tmp_path), pair=True)
    wait_until(lambda: any(kind == 'bound' for kind, _ in runtime.drain()))
    assert runtime.pairing_command == ''
    runtime.stop()
    wait_until(lambda: not runtime.running)


def test_runtime_holds_instance_lock_until_enrichment_thread_finishes(tmp_path, monkeypatch):
    import threading
    from qq_link_archive.cli import instance_lock
    from qq_link_archive.desktop_runtime import DesktopRuntime
    from qq_link_archive.service import ArchiveService
    entered, release, disconnected = threading.Event(), threading.Event(), threading.Event()
    def slow_enrich(self, *args):
        entered.set()
        assert release.wait(4)
        return 0
    monkeypatch.setattr(ArchiveService, 'enrich_pending', slow_enrich)
    class QQ:
        def __init__(self, *a):
            pass
        async def close(self):
            disconnected.set()
    class Gateway:
        def __init__(self, *a, **k):
            pass
        async def run(self):
            await asyncio.Event().wait()
    runtime = DesktopRuntime(qq_factory=QQ, gateway_factory=Gateway)
    config = settings(tmp_path)
    runtime.start(config)
    try:
        assert entered.wait(2)
        runtime.stop()
        assert disconnected.wait(2)
        time.sleep(0.1)  # allow coroutine cleanup; worker is still blocked
        assert runtime.running
        with pytest.raises(RuntimeError, match='已有机器人实例'):
            with instance_lock(config.db_path.with_suffix('.run.lock')):
                pass
    finally:
        release.set()
        wait_until(lambda: not runtime.running)


def test_pairing_existing_user_consumes_and_redacts_command(tmp_path):
    from qq_link_archive import ArchiveService, Store
    from qq_link_archive.bot import Bot, Pairing
    store = Store(tmp_path / 'binding.sqlite')
    store.allow('already-bound')
    pairing = Pairing('private-pairing-token')
    bot = Bot(ArchiveService(store), object(), pairing=pairing)
    payload = {'t': 'C2C_MESSAGE_CREATE', 'd': {'id': 'rebind', 'author': {'user_openid': 'already-bound'}, 'content': '绑定 private-pairing-token'}}
    assert bot.enqueue(payload)
    row = store.claim_inbox()
    assert row['content'] == '__paired__'
    assert pairing.used
