import asyncio
from dataclasses import replace
import json
import socket
import threading
import time
import pytest
from qq_relay.config import Settings


def wait_until(predicate, timeout=4):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('operation did not finish')


class QQ:
    def __init__(self, *args): pass
    async def close(self): pass


class Gateway:
    def __init__(self, qq, sink, on_status=None): self.callback = on_status
    async def run(self):
        self.callback('online')
        await asyncio.Event().wait()


def test_preferences_migrate_only_transport_config_and_encrypt_secrets(tmp_path):
    from qq_relay.preferences import _protect, load_preferences, save_preferences
    import base64
    path = tmp_path / 'desktop.json'
    old = {'version': 1, 'app_id': 'app', 'database': 'old-archive.sqlite', 'ai_base_url': 'old-ai',
           'allowed': ['alice'], 'protected_secrets': base64.b64encode(_protect(json.dumps({'app_secret': 'old-secret', 'ai_key': 'unused'}).encode())).decode()}
    path.write_text(json.dumps(old))
    config, remember = load_preferences(path)
    assert config.app_id == 'app' and config.app_secret == 'old-secret'
    assert config.allowed == ('alice',) and config.db_path == tmp_path / 'relay.sqlite'
    assert remember and len(config.api_key) >= 24
    save_preferences(path, config, True)
    text = path.read_text()
    assert config.api_key not in text and 'old-secret' not in text and 'old-ai' not in text
    restored, remember = load_preferences(path)
    assert remember and restored == config
    save_preferences(path, config, False)
    cleared, remember = load_preferences(path)
    assert not remember and not cleared.app_secret and cleared.api_key != config.api_key


def test_runtime_real_api_immediate_stop_restart_and_port_conflict(tmp_path):
    from qq_relay.runtime import Runtime
    config = Settings(tmp_path, 'app', 'secret', port=0)
    runtime = Runtime(qq_factory=QQ, gateway_factory=Gateway)
    runtime.start(config)
    wait_until(lambda: bool(runtime.api_url))
    import httpx
    assert httpx.get(runtime.api_url + '/v1/status', headers={'Authorization': 'Bearer '+config.api_key}, trust_env=False).json()['qq'] == 'online'
    assert runtime.pairing_command.startswith('/relay-bind ')
    with pytest.raises(RuntimeError): runtime.start(config)
    runtime.stop()
    wait_until(lambda: not runtime.running)
    assert not runtime.api_url and not runtime.pairing_command
    runtime.start(config)
    runtime.stop()
    wait_until(lambda: not runtime.running)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); sock.listen()
        runtime.start(replace(config, port=sock.getsockname()[1]))
        wait_until(lambda: not runtime.running)
    assert any(kind == 'error' and value for kind, value in runtime.drain())


def test_lock_survives_stop_until_sync_file_job_exits(tmp_path, monkeypatch):
    from qq_relay.runtime import Runtime, instance_lock
    from qq_relay.service import Relay
    entered, release = threading.Event(), threading.Event()
    def blocking():
        entered.set()
        assert release.wait(4)
    async def worker(self): await asyncio.to_thread(blocking)
    monkeypatch.setattr(Relay, 'file_worker', worker)
    runtime = Runtime(qq_factory=QQ, gateway_factory=Gateway)
    config = Settings(tmp_path, 'app', 'secret', port=0)
    runtime.start(config)
    try:
        assert entered.wait(3)
        runtime.stop()
        time.sleep(.1)
        assert runtime.running
        with pytest.raises(RuntimeError):
            with instance_lock(config.db_path.with_suffix('.run.lock')): pass
    finally:
        release.set()
        wait_until(lambda: not runtime.running)
    with instance_lock(config.db_path.with_suffix('.run.lock')): pass


def test_cli_and_source_launcher_show_relay_help(tmp_path):
    from pathlib import Path
    from qq_relay.cli import main
    import subprocess
    import sys
    assert main(['--config', str(tmp_path/'absent.json'), 'doctor']) == 0
    root = Path(__file__).parents[1]
    result = subprocess.run([sys.executable,str(root/'launch_desktop.pyw'),'--help'],capture_output=True,encoding='utf-8',env=dict(__import__('os').environ,PYTHONUTF8='1'))
    assert result.returncode == 0 and 'QQ 通信中转' in result.stdout


def test_cli_old_credentials_without_saved_api_key_fail_before_connecting(tmp_path, monkeypatch):
    import base64
    from qq_relay.preferences import _protect, save_preferences
    from qq_relay.cli import main
    from qq_relay.runtime import Runtime
    monkeypatch.delenv('QQ_RELAY_API_KEY', raising=False)
    path = tmp_path/'legacy.json'
    path.write_text(json.dumps({'version':1,'app_id':'app','protected_secrets':base64.b64encode(
        _protect(b'{"app_secret":"secret"}')).decode()}),encoding='utf-8')
    connected = []
    monkeypatch.setattr(Runtime,'run',lambda self,settings,pair:connected.append(settings.api_key))
    assert main(['--config',str(path),'run']) == 2
    assert not connected
    config = Settings(tmp_path,'app','secret')
    save_preferences(path,config,True)
    assert main(['--config',str(path),'run']) == 0 and connected == [config.api_key]


@pytest.mark.parametrize('key', ['汉'*24, 'a'*24+'\n', 'a'*8192], ids=['non-ascii','newline','too-long'])
def test_config_rejects_api_keys_that_cannot_be_used_in_http_headers(tmp_path, key):
    with pytest.raises(ValueError):
        Settings(tmp_path,api_key=key).validate(qq=False)

