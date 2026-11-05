import json
import tkinter as tk
import pytest


@pytest.fixture(scope='module')
def tk_root():
    root = tk.Tk(); root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def app(tmp_path, tk_root):
    from qq_relay.desktop import DesktopApp
    root = tk.Toplevel(tk_root); root.withdraw()
    window = DesktopApp(root, tmp_path / 'desktop.json')
    yield window
    window.close()


def test_ui_two_pages_masks_keys_and_saves_transport_only(app):
    assert len(app.tabs.tabs()) == 2
    app.fields['app_id'].set('test-app')
    app.fields['app_secret'].set('ui-secret')
    assert app.entries['app_secret'].cget('show') and app.entries['api_key'].cget('show')
    assert 'ai_model' not in app.fields and 'database' not in app.fields
    app.save()
    data = app.config_path.read_text(encoding='utf-8')
    assert 'ui-secret' not in data and json.loads(data)['app_id'] == 'test-app'
    assert '已保存' in app.notice.get()


def test_ui_missing_credentials_and_pair_copy(app):
    app.start()
    assert not app.runtime.running and 'AppID' in app.notice.get()
    app.runtime.pairing_command = '/relay-bind test-code'
    app.copy_pairing()
    assert app.root.clipboard_get() == '/relay-bind test-code'
    app.runtime.pairing_command = ''
    app.copy_pairing()
    assert '没有有效' in app.notice.get()

