import json
import time
import tkinter as tk

import pytest


@pytest.fixture(scope='module')
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def app(tmp_path, tk_root):
    from qq_link_archive.desktop import DesktopApp
    root = tk.Toplevel(tk_root)
    root.withdraw()
    window = DesktopApp(root, tmp_path / 'desktop.json')
    yield window
    window.close()
    if root.winfo_exists():
        root.update()


def pump_until(app, predicate):
    until = time.monotonic() + 4
    while time.monotonic() < until:
        app.root.update()
        if predicate():
            return
        time.sleep(0.015)
    raise AssertionError('UI result did not arrive')


def test_ui_saves_config_and_masks_secret(app):
    app.fields['app_id'].set('test-app')
    app.fields['app_secret'].set('ui-secret')
    assert app.entries['app_secret'].cget('show')
    app.save()
    data = app.config_path.read_text(encoding='utf-8')
    assert 'ui-secret' not in data
    assert json.loads(data)['app_id'] == 'test-app'
    assert '已保存' in app.notice.get()


def test_ui_missing_qq_credentials_stays_stopped(app):
    app.start()
    assert not app.runtime.running
    assert 'QQ_BOT_APP_ID' in app.notice.get()


def test_ui_search_detail_copy_and_export_real_database(app, tmp_path):
    from qq_link_archive import ArchiveService, Store
    store = Store(app.database_path())
    item = ArchiveService(store).ingest('local', 'm1', '线性代数课程 https://example.com/course').items[0]
    ArchiveService(store).ingest('local', 'm2', '其他 https://example.org/other')
    app.search_text.set('线性代数')
    app.refresh_archive()
    pump_until(app, lambda: len(app.tree.get_children()) == 1)
    assert str(item['id']) == app.tree.get_children()[0]
    app.tree.selection_set(str(item['id']))
    app.show_detail()
    assert 'https://example.com/course' in app.details.get('1.0', 'end')
    app.copy_url()
    assert app.root.clipboard_get() == 'https://example.com/course'
    dest = tmp_path / 'export.jsonl'
    app.export_to(dest)
    pump_until(app, dest.exists)
    assert len(dest.read_text(encoding='utf-8').splitlines()) == 2


def test_ui_copy_pairing_uses_current_command_and_hides_when_cleared(app):
    app.runtime.pairing_command = '绑定 private-test-code'
    app.pair_text.set(app.runtime.pairing_command)
    app.copy_pairing()
    assert app.root.clipboard_get() == '绑定 private-test-code'
    app.runtime.pairing_command = ''
    app.copy_pairing()
    assert '没有有效' in app.notice.get()


def test_ui_prevents_config_path_being_used_as_archive_database(app):
    app.fields['database'].set(str(app.config_path))
    app.save()
    assert not app.config_path.exists()
    assert '不能' in app.notice.get()


def test_ui_search_changed_during_query_shows_latest_results(app, monkeypatch):
    import threading
    from qq_link_archive import ArchiveService, Store
    service = ArchiveService(Store(app.database_path()))
    service.ingest('local', 'm1', '第一课 https://example.com/first')
    latest = service.ingest('local', 'm2', '第二课 https://example.com/second').items[0]
    entered, release = threading.Event(), threading.Event()
    original = Store.search
    def delayed_search(self, owner, query, limit):
        if query == '第一课':
            entered.set()
            assert release.wait(3)
        return original(self, owner, query, limit)
    monkeypatch.setattr(Store, 'search', delayed_search)
    app.search_text.set('第一课')
    app.refresh_archive()
    assert entered.wait(2)
    app.search_text.set('第二课')
    app.refresh_archive()
    release.set()
    pump_until(app, lambda: app.tree.get_children() == (str(latest['id']),))
    assert '第二课' in app.archive_caption.get()


def test_ui_close_waits_for_own_background_job(app):
    import threading
    entered, release = threading.Event(), threading.Event()
    callbacks = []
    def work():
        entered.set()
        assert release.wait(3)
    app._submit('closing-job', work, lambda result: callbacks.append(result))
    try:
        assert entered.wait(2)
        app.close()
        assert app.root.winfo_exists()
    finally:
        release.set()
    pump_until(app, lambda: not app.root.winfo_exists())
    assert callbacks == []
