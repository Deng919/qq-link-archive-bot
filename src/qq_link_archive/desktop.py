"""Native desktop manager; Tk widgets are only touched on their main thread."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog, ttk
import webbrowser

from .cli import online_doctor
from .config import Settings
from .desktop_config import load_preferences, save_preferences
from .desktop_runtime import DesktopRuntime, safe_error
from .storage import Store

BG, INK, MUTED, ACCENT = '#f4f6f7', '#18282c', '#66767a', '#176b5b'
STATES = {'stopped': '已停止', 'connecting': '连接中', 'online': '在线', 'reconnecting': '重连中'}


class DesktopApp:
    def __init__(self, root, config_path):
        self.root, self.config_path = root, Path(config_path).resolve()
        self.runtime = DesktopRuntime()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='QQArchiveUI')
        self.jobs = []
        self.closing = False
        self.stopping = False
        self.active_settings = None
        self.rows = {}
        self.poll_id = None
        root.title('QQ 链接归档机器人')
        root.geometry('1080x790')
        root.minsize(940, 710)
        root.configure(bg=BG)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.notice = tk.StringVar(value='先填写 QQ 配置，再测试连接并启动机器人。')
        self.status = tk.StringVar(value='已停止')
        self.pair_text = tk.StringVar()
        self.search_text = tk.StringVar()
        self.archive_caption = tk.StringVar(value='最近200条归档；可按标题、网址、摘要和备注搜索。')
        self.remember = tk.BooleanVar(value=False)
        self.ai_enabled = tk.BooleanVar(value=False)
        self.pair_on_start = tk.BooleanVar(value=True)
        self.fields = {key: tk.StringVar() for key in ('app_id', 'app_secret', 'database', 'allowed', 'ai_base_url', 'ai_model', 'ai_key')}
        self.entries = {}
        self._style()
        self._build()
        try:
            settings, remember = load_preferences(self.config_path)
            self._fill(settings)
            self.remember.set(remember)
        except ValueError as exc:
            self.fields['database'].set(str(self.config_path.parent / 'archive.sqlite'))
            self.notice.set(str(exc))
        self.poll_id = root.after(100, self._poll)

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', font=('Microsoft YaHei UI', 10), foreground=INK)
        style.configure('TFrame', background=BG)
        style.configure('TLabel', background=BG)
        style.configure('Muted.TLabel', foreground=MUTED)
        style.configure('Heading.TLabel', font=('Microsoft YaHei UI', 14, 'bold'))
        style.configure('Brand.TLabel', font=('Microsoft YaHei UI', 21, 'bold'))
        style.configure('Status.TLabel', foreground=ACCENT, padding=(16, 8), background='#e1efe9')
        style.configure('TButton', padding=(14, 8), borderwidth=1)
        style.configure('Accent.TButton', background=ACCENT, foreground='white')
        style.map('Accent.TButton', background=[('active', '#105649'), ('disabled', '#b3c5bf')])
        style.configure('TNotebook', background=BG, borderwidth=0)
        style.configure('TNotebook.Tab', padding=(24, 12))
        style.configure('TEntry', padding=7, fieldbackground='white')
        style.configure('Treeview', rowheight=32, background='white', fieldbackground='white')
        style.configure('Treeview.Heading', font=('Microsoft YaHei UI', 10, 'bold'), padding=8)

    def _build(self):
        wrapper = ttk.Frame(self.root, padding=24)
        wrapper.pack(fill='both', expand=True)
        header = ttk.Frame(wrapper)
        header.pack(fill='x', pady=(0, 18))
        ttk.Label(header, text='QQ 链接归档', style='Brand.TLabel').pack(side='left')
        ttk.Label(header, textvariable=self.status, style='Status.TLabel').pack(side='right')
        ttk.Label(wrapper, text='把链接发到 QQ，随时查找你的收藏。', style='Muted.TLabel').pack(anchor='w', pady=(0, 18))
        self.tabs = ttk.Notebook(wrapper)
        self.tabs.pack(fill='both', expand=True)
        self.config_page = ttk.Frame(self.tabs, padding=20)
        self.run_page = ttk.Frame(self.tabs, padding=20)
        self.archive_page = ttk.Frame(self.tabs, padding=20)
        for page, title in ((self.config_page, '连接配置'), (self.run_page, '运行与绑定'), (self.archive_page, '归档库')):
            self.tabs.add(page, text=title)
        self._config_page()
        self._run_page()
        self._archive_page()
        ttk.Label(wrapper, textvariable=self.notice, wraplength=990, style='Muted.TLabel').pack(fill='x', pady=(14, 0))

    def _entry(self, parent, row, title, key, secret=False):
        ttk.Label(parent, text=title).grid(row=row, column=0, sticky='w', padx=(0, 18), pady=5)
        entry = ttk.Entry(parent, textvariable=self.fields[key], show='•' if secret else '')
        entry.grid(row=row, column=1, sticky='ew', pady=5)
        self.entries[key] = entry
        return entry

    def _config_page(self):
        page = self.config_page
        page.columnconfigure(1, weight=1)
        ttk.Label(page, text='连接你的 QQ 机器人', style='Heading.TLabel').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        ttk.Label(page, text='在 QQ 开放平台创建机器人，选择 WebSocket，并把自己的 QQ 加入内部体验号码。', style='Muted.TLabel', wraplength=880).grid(row=1, column=0, columnspan=2, sticky='w', pady=(0, 12))
        self._entry(page, 2, 'AppID', 'app_id')
        self._entry(page, 3, 'AppSecret', 'app_secret', True)
        self._entry(page, 4, '归档数据库', 'database')
        self._entry(page, 5, '允许的 OpenID（可选）', 'allowed')
        ttk.Label(page, text='首次使用可留空，通过“运行与绑定”完成绑定；多个 OpenID 用逗号分隔。', style='Muted.TLabel').grid(row=6, column=1, sticky='w', pady=(0, 6))
        self.remember_button = ttk.Checkbutton(page, text='记住密钥（使用当前 Windows 用户加密）', variable=self.remember)
        self.remember_button.grid(row=7, column=1, sticky='w', pady=(0, 10))
        self.ai_button = ttk.Checkbutton(page, text='使用 Cockpit 本地 API 生成摘要和标签', variable=self.ai_enabled, command=self._controls)
        self.ai_button.grid(row=8, column=0, columnspan=2, sticky='w', pady=(6, 4))
        self._entry(page, 9, '接口地址', 'ai_base_url')
        self._entry(page, 10, '模型名称', 'ai_model')
        self._entry(page, 11, '接口密钥（可选）', 'ai_key', True)
        buttons = ttk.Frame(page)
        buttons.grid(row=12, column=0, columnspan=2, sticky='w', pady=(15, 0))
        self.save_button = ttk.Button(buttons, text='保存配置', style='Accent.TButton', command=self.save)
        self.save_button.pack(side='left', padx=(0, 10))
        self.test_button = ttk.Button(buttons, text='测试 QQ 连接', command=self.test_connection)
        self.test_button.pack(side='left', padx=(0, 10))
        ttk.Button(buttons, text='打开 QQ 开放平台', command=lambda: webbrowser.open('https://q.qq.com/#/apps')).pack(side='left')

    def _run_page(self):
        page = self.run_page
        ttk.Label(page, text='启动后，直接在 QQ 中发送链接', style='Heading.TLabel').pack(anchor='w', pady=(0, 10))
        ttk.Label(page, text='在线状态由 QQ 网关确认。关闭窗口会停止此窗口启动的机器人。', style='Muted.TLabel').pack(anchor='w', pady=(0, 18))
        buttons = ttk.Frame(page)
        buttons.pack(fill='x')
        self.start_button = ttk.Button(buttons, text='启动机器人', style='Accent.TButton', command=self.start)
        self.start_button.pack(side='left', padx=(0, 10))
        self.stop_button = ttk.Button(buttons, text='停止', command=self.stop, state='disabled')
        self.stop_button.pack(side='left', padx=(0, 10))
        self.new_pair_button = ttk.Button(buttons, text='生成新绑定命令', command=self.runtime.request_pairing, state='disabled')
        self.new_pair_button.pack(side='left')
        ttk.Checkbutton(page, text='启动时生成绑定命令（首次使用请勾选）', variable=self.pair_on_start).pack(anchor='w', pady=(14, 24))
        ttk.Label(page, text='绑定自己的 QQ', style='Heading.TLabel').pack(anchor='w', pady=(0, 8))
        ttk.Label(page, text='将下面的命令发到机器人单聊。命令10分钟内有效，成功使用一次后清除。', style='Muted.TLabel').pack(anchor='w')
        bind = ttk.Frame(page)
        bind.pack(fill='x', pady=(12, 12))
        ttk.Entry(bind, textvariable=self.pair_text, state='readonly').pack(side='left', fill='x', expand=True, padx=(0, 10))
        ttk.Button(bind, text='复制绑定命令', command=self.copy_pairing).pack(side='right')
        ttk.Label(page, text='运行提示', style='Heading.TLabel').pack(anchor='w', pady=(18, 8))
        self.logs = tk.Text(page, height=9, bg='white', fg=INK, relief='flat', padx=12, pady=12, font=('Microsoft YaHei UI', 10), state='disabled', wrap='word')
        self.logs.pack(fill='both', expand=True)
        self._log('首次使用：填写配置 → 测试连接 → 启动 → 在 QQ 中绑定。')
        self._log('网页若因代理 DNS 被拒绝抓取，原始链接仍会保存，可在归档库查看状态。')

    def _archive_page(self):
        page = self.archive_page
        bar = ttk.Frame(page)
        bar.pack(fill='x', pady=(0, 10))
        search = ttk.Entry(bar, textvariable=self.search_text)
        search.pack(side='left', fill='x', expand=True, padx=(0, 8))
        search.bind('<Return>', lambda event: self.refresh_archive())
        ttk.Button(bar, text='搜索 / 刷新', command=self.refresh_archive).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='导出全部', command=self.choose_export).pack(side='left')
        ttk.Label(page, textvariable=self.archive_caption, style='Muted.TLabel').pack(anchor='w', pady=(0, 10))
        table = ttk.Frame(page)
        table.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(table, columns=('id', 'title', 'status', 'tags'), show='headings', selectmode='browse', height=7)
        for column, title, width in (('id', '编号', 65), ('title', '标题 / 网址', 430), ('status', '整理状态', 115), ('tags', '分类', 180)):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, minwidth=50, stretch=(column == 'title'))
        self.tree.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>', lambda event: self.show_detail())
        self.details = tk.Text(page, height=8, bg='white', fg=INK, relief='flat', padx=12, pady=12, font=('Microsoft YaHei UI', 10), wrap='word', state='disabled')
        self.details.pack(fill='x', pady=(14, 8))
        ttk.Button(page, text='复制所选网址', command=self.copy_url).pack(anchor='w')
        self.tabs.bind('<<NotebookTabChanged>>', lambda event: self.refresh_archive() if self.tabs.select() == str(self.archive_page) else None)

    def _fill(self, settings):
        for key in ('app_id', 'app_secret', 'ai_base_url', 'ai_model', 'ai_key'):
            self.fields[key].set(getattr(settings, key))
        self.fields['database'].set(str(settings.db_path))
        self.fields['allowed'].set(','.join(settings.allowed))
        self.ai_enabled.set(bool(settings.ai_base_url))
        self._controls()

    def database_path(self):
        if self.runtime.running and self.active_settings:
            return self.active_settings.db_path
        raw = self.fields['database'].get().strip()
        if not raw:
            raise ValueError('请填写归档数据库路径')
        path = Path(raw).expanduser().resolve()
        if path == self.config_path:
            raise ValueError('数据库路径不能与桌面配置文件相同')
        return path

    def settings(self):
        values = {key: value.get().strip() for key, value in self.fields.items()}
        env = {'QQ_ARCHIVE_DB': str(self.database_path()), 'QQ_BOT_APP_ID': values['app_id'], 'QQ_BOT_APP_SECRET': values['app_secret'], 'QQ_ARCHIVE_ALLOWED_OPENIDS': values['allowed']}
        if self.ai_enabled.get():
            env.update(QQ_ARCHIVE_AI_BASE_URL=values['ai_base_url'], QQ_ARCHIVE_AI_MODEL=values['ai_model'], QQ_ARCHIVE_AI_KEY=values['ai_key'])
            if not values['ai_base_url'] or not values['ai_model']:
                raise ValueError('启用摘要时，请填写 Cockpit 接口地址和模型名称')
        return Settings.from_env(env)

    def save(self):
        try:
            save_preferences(self.config_path, self.settings(), self.remember.get())
            self.notice.set('配置已保存。' + ('密钥已使用 Windows 加密。' if self.remember.get() else '密钥仅在本次窗口使用。'))
        except Exception as exc:
            self.notice.set(str(exc) if isinstance(exc, ValueError) else safe_error(exc))

    def _submit(self, key, work, done):
        if self.closing or any(k == key and not future.done() for k, future, _ in self.jobs):
            self.notice.set('正在处理，请稍候。')
            return
        self.jobs.append((key, self.pool.submit(work), done))

    def test_connection(self):
        try:
            settings = self.settings()
            settings.require_qq()
            self.notice.set('正在验证 QQ 鉴权与网关接口…')
            def work():
                import asyncio
                asyncio.run(online_doctor(settings))
            self._submit('connection', work, lambda result: self.notice.set('QQ 鉴权与网关接口可用；可前往“运行与绑定”启动。'))
        except ValueError as exc:
            self.notice.set(str(exc))

    def start(self):
        try:
            settings = self.settings()
            self.runtime.start(settings, pair=self.pair_on_start.get())
            self.active_settings = settings
            self.status.set('连接中')
            self.notice.set('正在启动；绑定命令会显示在“运行与绑定”中。')
            self._controls()
        except Exception as exc:
            self.notice.set(str(exc) if isinstance(exc, (ValueError, RuntimeError)) else safe_error(exc))

    def stop(self):
        self.stopping = True
        self.status.set('停止中')
        self.notice.set('正在停止，等待当前后台任务结束…')
        self.runtime.stop()
        self._controls()

    def copy_pairing(self):
        command = self.runtime.pairing_command
        if not command:
            self.pair_text.set('')
            self.notice.set('当前没有有效绑定命令，请启动机器人或生成新命令。')
            return
        self._copy(command)
        self.notice.set('已复制，请只发给机器人单聊。')

    def _copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def refresh_archive(self):
        try:
            path, query = self.database_path(), self.search_text.get().strip()
            if self.closing or any(key == 'archive' for key, _, _ in self.jobs):
                return
            def work():
                store = Store(path)
                return store.search(None, query, 200) if query else store.list(None, 200)
            def done(items):
                if (path, query) != (self.database_path(), self.search_text.get().strip()):
                    self.refresh_archive()
                    return
                self.rows = {str(item['id']): item for item in items}
                self.tree.delete(*self.tree.get_children())
                for item in items:
                    status = {'pending': '等待整理', 'complete': '完成', 'failed': '整理失败'}.get(item['status'], item['status'])
                    self.tree.insert('', 'end', iid=str(item['id']), values=(item['id'], item['title'] or item['original_url'], status, '、'.join(item['tags']) or '未分类'))
                self._details('选择一条归档查看详情。' if items else '暂无归档。启动后将链接发送给 QQ 机器人即可收藏。')
                self.archive_caption.set(f'{"搜索：" + query + " · " if query else "最近归档 · "}{len(items)} 条（最多显示200条；导出包含全部记录）')
            self._submit('archive', work, done)
        except ValueError as exc:
            self.notice.set(str(exc))

    def _details(self, value):
        self.details.configure(state='normal')
        self.details.delete('1.0', 'end')
        self.details.insert('1.0', value)
        self.details.configure(state='disabled')

    def show_detail(self):
        selected = self.tree.selection()
        if selected and selected[0] in self.rows:
            item = self.rows[selected[0]]
            self._details(f'#{item["id"]} {item["title"] or "未命名链接"}\n{item["original_url"]}\n分类：{"、".join(item["tags"]) or "未分类"}\n备注：{"；".join(item["notes"])}\n摘要：{item["summary"] or "暂无"}\n整理提示：{item["error"] or "无"}')

    def copy_url(self):
        selected = self.tree.selection()
        if selected and selected[0] in self.rows:
            self._copy(self.rows[selected[0]]['original_url'])
            self.notice.set('已复制原始网址。')

    def choose_export(self):
        target = filedialog.asksaveasfilename(parent=self.root, title='导出全部归档', defaultextension='.jsonl', initialfile='qq-links.jsonl', filetypes=[('JSON Lines', '*.jsonl')])
        if target:
            self.export_to(Path(target))

    def export_to(self, target):
        try:
            path = self.database_path()
            target = Path(target).resolve()
            if target in (path, self.config_path):
                raise ValueError('导出文件不能覆盖数据库或配置文件')
            def work():
                target.write_text(Store(path).export(), encoding='utf-8')
            self._submit('export', work, lambda result: self.notice.set(f'已导出到 {target}'))
        except ValueError as exc:
            self.notice.set(str(exc))

    def _log(self, value):
        self.logs.configure(state='normal')
        self.logs.insert('end', datetime.now().strftime('%H:%M:%S') + '  ' + value + '\n')
        if int(self.logs.index('end-1c').split('.')[0]) > 150:
            self.logs.delete('1.0', '20.0')
        self.logs.see('end')
        self.logs.configure(state='disabled')

    def _controls(self):
        running = self.runtime.running
        for key, entry in self.entries.items():
            disabled = running or (key.startswith('ai_') and not self.ai_enabled.get())
            entry.configure(state='disabled' if disabled else 'normal')
        for control in (self.remember_button, self.ai_button, self.save_button, self.test_button):
            control.configure(state='disabled' if running else 'normal')
        self.start_button.configure(state='disabled' if running or self.closing else 'normal')
        self.stop_button.configure(state='normal' if running and not self.stopping else 'disabled')
        self.new_pair_button.configure(state='normal' if running and not self.stopping else 'disabled')

    def _poll(self):
        for kind, value in self.runtime.drain():
            if kind == 'status':
                self.status.set('停止中' if self.stopping and self.runtime.running else STATES.get(value, value))
                if value == 'online':
                    self._log('QQ 网关已确认在线。')
            elif kind == 'pairing':
                self.pair_text.set(value)
            elif kind in ('log', 'error'):
                self._log(value)
                self.notice.set(value)
            elif kind in ('bound', 'pairing_expired'):
                self._log('QQ 账号绑定成功。' if kind == 'bound' else '绑定命令已过期，可生成新命令。')
        for job in self.jobs[:]:
            _, future, done = job
            if future.done():
                self.jobs.remove(job)
                try:
                    value = future.result()
                    if not self.closing:
                        done(value)
                except Exception as exc:
                    self.notice.set(safe_error(exc))
        if not self.runtime.running:
            self.stopping = False
        self._controls()
        if self.closing and not self.runtime.running and not self.jobs:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.root.destroy()
            return
        self.poll_id = self.root.after(100, self._poll)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.stop()
        if not self.runtime.running and not self.jobs:
            if self.poll_id:
                self.root.after_cancel(self.poll_id)
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description='QQ 链接归档桌面管理器')
    home = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
    parser.add_argument('--config', type=Path, default=home / 'data' / 'desktop-settings.json')
    args = parser.parse_args(argv)
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('QQLinkArchiveBot.Desktop')
    root = tk.Tk()
    DesktopApp(root, args.config)
    root.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
