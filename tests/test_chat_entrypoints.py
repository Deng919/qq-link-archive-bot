import asyncio
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


def test_chat_source_and_cli_help_and_missing_keys_do_not_connect(tmp_path,capsys):
    from qq_chat.cli import main
    assert main(['--config',str(tmp_path/'missing.json'),'run'])==2
    assert '密钥' in capsys.readouterr().out
    root=Path(__file__).parents[1]
    result=subprocess.run([sys.executable,str(root/'launch_chat_desktop.pyw'),'--help'],
                          capture_output=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1'))
    assert result.returncode==0 and 'QQ AI 聊天' in result.stdout


def test_chat_runtime_lock_stop_before_network_and_restart(tmp_path):
    from qq_chat.config import ChatSettings
    from qq_chat.runtime import ChatRuntime, instance_lock
    settings=ChatSettings(tmp_path,relay_key='r'*32,ai_key='fake')
    with instance_lock(tmp_path/'chat.run.lock'):
        with pytest.raises(RuntimeError):
            with instance_lock(tmp_path/'chat.run.lock'): pass
    runtime=ChatRuntime()
    for _ in range(2):
        runtime.start(settings)
        with pytest.raises(RuntimeError): runtime.start(settings)
        runtime.stop()
        deadline=time.monotonic()+12
        while runtime.running and time.monotonic()<deadline: time.sleep(.02)
        assert not runtime.running
    assert not any(k=='error' for k,v in runtime.drain())


def test_chat_desktop_saves_masked_separate_settings_without_starting(tmp_path):
    import tkinter as tk
    from qq_chat.desktop import ChatDesktop
    from qq_chat.config import load_settings
    root=tk.Tk(); root.withdraw()
    app=ChatDesktop(root,tmp_path/'settings.json')
    try:
        assert len(app.tabs.tabs())==2
        assert app.entries['relay_key'].cget('show')
        assert app.entries['ai_key'].cget('show')
        app.fields['relay_key'].set('r'*32); app.fields['ai_key'].set('fake-key')
        app.remember.set(True); app.save()
        settings,remember=load_settings(tmp_path/'settings.json')
        assert remember and settings.ai_key=='fake-key'
        assert not app.runtime.running
        assert not (tmp_path/'chat.sqlite').exists()
    finally: app.close()
