"""Native transport configuration. Business modules run outside this process."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import secrets
import tkinter as tk
from tkinter import ttk, filedialog
from .config import Settings
from .preferences import load_preferences, save_preferences
from .runtime import Runtime, safe_error

STATES = {'stopped': '已停止', 'connecting': '连接中', 'online': '在线', 'reconnecting': '重连中'}
MIB = 1024 * 1024


class DesktopApp:
    def __init__(self, root, config_path):
        self.root, self.config_path = root, Path(config_path).resolve()
        root.title('QQ 通信中转')
        root.geometry('880x730'); root.minsize(780, 680)
        self.runtime = Runtime()
        self.wechat_allowed = ()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='QQRelayCheck')
        self.jobs = []
        self.closing = False
        self.poll_id = None
        error = ''
        try: config, remember = load_preferences(self.config_path)
        except ValueError as exc:
            config, remember, error = Settings(self.config_path.parent), False, str(exc)
        self.wechat_allowed = config.wechat_allowed
        self.personal_qq_config = {k:getattr(config,k) for k in ('personal_qq_url','personal_qq_key','personal_qq_account','personal_qq_allowed')}
        self.notice = tk.StringVar(value=error or '填写 QQ 凭据，启动后将绑定命令发给机器人。')
        self.remember = tk.BooleanVar(value=remember)
        self.pair = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value='QQ：已停止')
        self.api_status = tk.StringVar(value='API：已停止')
        self.pair_text = tk.StringVar()
        self.stats = tk.StringVar(value='事件游标 0 · 等待发送 0')
        values = {'app_id': config.app_id, 'app_secret': config.app_secret, 'api_key': config.api_key,
            'port': str(config.port), 'allowed': '\n'.join(config.allowed), 'data_dir': str(config.data_dir),
            'file_limit_mb': str(config.file_limit // MIB), 'file_quota_mb': str(config.file_quota // MIB),
            'event_mb': str(config.event_bytes // MIB), 'retention_days': str(config.retention_days),
            'reply_seconds': str(config.reply_seconds), 'wechat_url': config.wechat_url,
            'wechat_key': config.wechat_key}
        self.fields = {key: tk.StringVar(value=value) for key, value in values.items()}
        self.entries, self.config_controls = {}, []
        outer = ttk.Frame(root, padding=18); outer.pack(fill='both', expand=True)
        ttk.Label(outer, text='QQ 通信中转', font=('Microsoft YaHei UI', 19, 'bold')).pack(anchor='w')
        ttk.Label(outer, text='QQ 单聊 ↔ 本机 API ↔ 你的业务模块', foreground='#596579').pack(anchor='w', pady=(4, 14))
        self.tabs = ttk.Notebook(outer); self.tabs.pack(fill='both', expand=True)
        config_tab, run_tab = ttk.Frame(self.tabs, padding=14), ttk.Frame(self.tabs, padding=14)
        self.tabs.add(config_tab, text='连接配置'); self.tabs.add(run_tab, text='运行状态')
        config_tab.columnconfigure(1, weight=1)
        labels = [('app_id','QQ AppID'),('app_secret','QQ AppSecret'),('port','本机 API 端口'),
            ('api_key','本机 API 密钥'),('allowed','允许的 OpenID（逗号分隔）'),('data_dir','传输数据目录'),
            ('file_limit_mb','单文件上限（MiB，最大200）'),('file_quota_mb','文件缓存总额（MiB）'),
            ('event_mb','事件容量（MiB）'),('retention_days','保留天数'),('reply_seconds','回复有效期预算（秒）'),
            ('wechat_url','微信本机适配器地址'),('wechat_key','微信适配器密钥')]
        for row, (key, label) in enumerate(labels):
            ttk.Label(config_tab, text=label).grid(row=row, column=0, sticky='w', pady=4, padx=(0, 10))
            entry = ttk.Entry(config_tab, textvariable=self.fields[key], show='●' if key in ('app_secret', 'api_key', 'wechat_key') else '')
            entry.grid(row=row, column=1, sticky='ew', pady=4)
            self.entries[key] = entry; self.config_controls.append(entry)
        # Allowlist uses one line in the form and is normalized only as identifiers.
        self.fields['allowed'].set(', '.join(config.allowed))
        actions = ttk.Frame(config_tab); actions.grid(row=len(labels), column=0, columnspan=2, sticky='ew', pady=(10, 4))
        for label, command in [('选择目录',self.choose_dir),('生成 API 密钥',self.new_key),('测试 QQ 连接',self.test_connection),('保存配置',self.save)]:
            button = ttk.Button(actions, text=label, command=command); button.pack(side='left', padx=(0,8)); self.config_controls.append(button)
        remember_control = ttk.Checkbutton(config_tab, text='记住密钥（使用当前 Windows 用户加密；未勾选则仅本次窗口有效）', variable=self.remember)
        remember_control.grid(row=len(labels)+1, column=0, columnspan=2, sticky='w', pady=5); self.config_controls.append(remember_control)
        ttk.Label(config_tab, text='仅监听 127.0.0.1；微信适配器也必须是本机HTTP服务。旧归档数据仍保留在原位置。', foreground='#596579').grid(row=len(labels)+2, column=0,columnspan=2,sticky='w',pady=6)
        ttk.Label(run_tab, textvariable=self.status, font=('Microsoft YaHei UI',13,'bold')).pack(anchor='w')
        ttk.Label(run_tab, textvariable=self.api_status).pack(anchor='w',pady=8)
        ttk.Label(run_tab, textvariable=self.stats).pack(anchor='w',pady=4)
        buttons = ttk.Frame(run_tab); buttons.pack(fill='x',pady=12)
        self.start_button = ttk.Button(buttons,text='启动',command=self.start); self.start_button.pack(side='left',padx=(0,8))
        self.stop_button = ttk.Button(buttons,text='停止',command=self.stop); self.stop_button.pack(side='left',padx=(0,8))
        self.new_pair_button = ttk.Button(buttons,text='生成绑定命令',command=self.runtime.request_pairing); self.new_pair_button.pack(side='left',padx=(0,8))
        ttk.Checkbutton(buttons,text='启动时生成绑定命令',variable=self.pair).pack(side='left')
        ttk.Label(run_tab,text='在 QQ 机器人单聊中发送以下命令（10分钟内一次有效）：').pack(anchor='w',pady=(8,5))
        ttk.Entry(run_tab,textvariable=self.pair_text,state='readonly').pack(fill='x')
        copy = ttk.Frame(run_tab); copy.pack(fill='x',pady=8)
        ttk.Button(copy,text='复制绑定命令',command=self.copy_pairing).pack(side='left',padx=(0,8))
        ttk.Button(copy,text='复制 API 密钥',command=self.copy_key).pack(side='left')
        ttk.Label(run_tab,text='接入：GET /v1/events 长轮询收取原始消息；POST /v1/messages 回传文本或文件。\n文件通过 /v1/files 上传和读取；分类、AI 和归档由调用方处理。',wraplength=760,justify='left').pack(anchor='w',pady=12)
        self.log = tk.Text(run_tab,height=8,wrap='word',state='disabled',font=('Consolas',10))
        self.log.pack(fill='both',expand=True)
        ttk.Label(outer,textvariable=self.notice,wraplength=800).pack(anchor='w',pady=(10,0))
        root.protocol('WM_DELETE_WINDOW',self.close)
        self._poll()

    def settings(self):
        values = {k:v.get().strip() for k,v in self.fields.items() if k not in ('app_secret','api_key')}
        directory = Path(values['data_dir']).expanduser().resolve()
        if directory in (self.config_path, self.config_path.parent / 'archive.sqlite') or directory.suffix in ('.sqlite','.json'):
            raise ValueError('传输数据目录必须是目录，不能使用配置文件或旧数据库路径')
        try:
            config = Settings(directory, values['app_id'], self.fields['app_secret'].get(), self.fields['api_key'].get(),
                int(values['port']), tuple(v.strip() for v in values['allowed'].replace('\n',',').split(',') if v.strip()),
                int(values['file_limit_mb'])*MIB, int(values['file_quota_mb'])*MIB, int(values['retention_days']),
                int(values['event_mb'])*MIB, int(values['reply_seconds']),
                values['wechat_url'], self.fields['wechat_key'].get(), self.wechat_allowed, **self.personal_qq_config)
        except ValueError: raise ValueError('端口、容量、天数和有效期请填写整数') from None
        config.validate(qq=False)
        return config

    def save(self):
        try:
            save_preferences(self.config_path, self.settings(), self.remember.get())
            self.notice.set('配置已保存：' + str(self.config_path))
        except ValueError as exc: self.notice.set(str(exc))
        except Exception as exc: self.notice.set(safe_error(exc))

    def start(self):
        try:
            config = self.settings(); config.validate()
            save_preferences(self.config_path,config,self.remember.get())
            self.runtime.start(config,self.pair.get())
            self.tabs.select(1); self.notice.set('正在启动中转服务')
        except (ValueError,RuntimeError) as exc: self.notice.set(str(exc))
        except Exception as exc: self.notice.set(safe_error(exc))

    def stop(self):
        self.runtime.stop()
        if self.runtime.running: self.notice.set('停止中，等待在途文件任务退出…')

    def choose_dir(self):
        directory = filedialog.askdirectory(parent=self.root)
        if directory: self.fields['data_dir'].set(directory)

    def new_key(self):
        self.fields['api_key'].set(secrets.token_urlsafe(32))
        self.notice.set('已生成新密钥，保存配置并重新启动后生效')

    def _copy(self, text):
        self.root.clipboard_clear(); self.root.clipboard_append(text)

    def copy_key(self):
        self._copy(self.fields['api_key'].get()); self.notice.set('API 密钥已复制，请只提供给可信的本机模块')

    def copy_pairing(self):
        if not self.runtime.pairing_command: self.notice.set('当前没有有效的绑定命令'); return
        self._copy(self.runtime.pairing_command); self.notice.set('绑定命令已复制')

    def test_connection(self):
        try:
            config = self.settings(); config.validate()
            if self.jobs: return
            from .qq import QQClient
            def check():
                async def run():
                    qq = QQClient(config.app_id,config.app_secret)
                    try: await qq.token(); await qq.gateway()
                    finally: await qq.close()
                asyncio.run(run())
            self.jobs.append(self.pool.submit(check)); self.notice.set('正在验证 QQ token 和 gateway…')
        except ValueError as exc: self.notice.set(str(exc))

    def _log(self, message):
        self.log.configure(state='normal'); self.log.insert('end',str(message)+'\n')
        if int(self.log.index('end-1c').split('.')[0]) > 200: self.log.delete('1.0','2.0')
        self.log.see('end'); self.log.configure(state='disabled')

    def _poll(self):
        for kind,value in self.runtime.drain():
            if kind == 'status': self.status.set('QQ：'+STATES.get(value,value))
            elif kind == 'api': self.api_status.set('API：'+(value or '已停止'))
            elif kind == 'pairing': self.pair_text.set(value)
            elif kind == 'stats':
                self.stats.set(f"事件游标 {value['latest_cursor']} · 等待发送 {value['queued_messages']}" + (' · 网关恢复存在缺口' if value['recovery_gap'] else ''))
            elif kind in ('error','log'): self._log(value); self.notice.set(value)
            elif kind == 'bound': self.notice.set('QQ 用户已绑定'); self._log('QQ 用户已绑定')
            elif kind == 'pairing_expired': self.notice.set('绑定命令已过期，可重新生成')
        for job in self.jobs[:]:
            if job.done():
                self.jobs.remove(job)
                try: job.result(); self.notice.set('QQ token 和 gateway 验证通过；启动后等待网关在线')
                except Exception as exc: self.notice.set(safe_error(exc))
        running = self.runtime.running
        for control in self.config_controls: control.configure(state='disabled' if running or self.jobs or self.closing else 'normal')
        self.start_button.configure(state='disabled' if running or self.jobs or self.closing else 'normal')
        self.stop_button.configure(state='normal' if running and not self.closing else 'disabled')
        self.new_pair_button.configure(state='normal' if running and not self.closing else 'disabled')
        if self.closing and not running and not self.jobs:
            self.pool.shutdown(wait=False); self.root.destroy(); return
        self.poll_id = self.root.after(100,self._poll)

    def close(self):
        if self.closing: return
        self.closing = True; self.stop()
        if not self.runtime.running and not self.jobs:
            if self.poll_id: self.root.after_cancel(self.poll_id)
            self.pool.shutdown(wait=False); self.root.destroy()


def main(argv=None):
    from .cli import default_config
    parser = argparse.ArgumentParser(description='QQ 通信中转桌面管理器')
    parser.add_argument('--config',type=Path,default=default_config())
    args = parser.parse_args(argv)
    import sys
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('QQMessageRelay.Desktop')
    root = tk.Tk(); DesktopApp(root,args.config); root.mainloop()
    return 0
