"""Separate native chat settings and lifecycle; transport stays independent."""
import argparse
import asyncio
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from .config import ChatSettings,load_settings,save_settings
from .runtime import ChatRuntime
from .worker import ChatProblem,check_ai,check_relay


STATES={'stopped':'已停止','starting':'正在连接','listening':'中转就绪，可直接发消息','waiting_qq':'等待QQ上线',
        'generating':'AI 正在生成回答','sending':'正在确认回复','paused':'已暂停，请检查错误'}

ERRORS={'ai_http_401':'Cockpit密钥验证失败，请检查Cockpit密钥（401）',
        'ai_http_403':'Cockpit拒绝访问，请检查账号或模型权限（403）',
        'ai_http_404':'Cockpit接口或模型不存在，请检查地址和模型（404）',
        'relay_http_401':'中转密钥验证失败，请重新复制中转API密钥（401）',
        'relay_network_unavailable':'无法连接中转，请确认QQ中转已启动、地址和端口正确',
        'ai_network_unavailable':'暂时无法连接Cockpit，请检查Cockpit本地API服务',
        'relay_source_reset_use_new_data_directory':'中转数据已重置，请为此连接设置新的聊天数据目录',
        'relay_delivery_pending_restart_to_check':'回复结果仍未确认；重新启动聊天后继续查询，不会重复生成',
        'relay_idempotency_conflict':'发送记录冲突，已暂停；请检查中转是否更换了数据目录',
        'relay_target_not_allowed':'此QQ用户已取消授权，跳过回复并继续处理其他消息'}
ERRORS.update(relay_update_required='请关闭旧QQ中转窗口，通过start-desktop.vbs启动0.2.2或更新版本',
              relay_stream_changed='中转数据库已更换，已暂停以防回复错人；请使用新的聊天数据目录')


class ChatDesktop:
    def __init__(self,root,config_path):
        self.root=root; self.config_path=Path(config_path).resolve(); self.runtime=ChatRuntime()
        self.check_runtime=None; self.closing=False; self.poll_id=None
        root.title('QQ AI 聊天'); root.geometry('880x650'); root.minsize(800,610)
        error=''
        try: settings,remember=load_settings(self.config_path)
        except ValueError as exc: settings,remember,error=ChatSettings(self.config_path.parent),False,str(exc)
        self.identity_map=settings.identity_map
        self.remember=tk.BooleanVar(value=remember)
        self.notice=tk.StringVar(value=error or '直接发消息，AI会结合上下文理解用途并回应。')
        self.status=tk.StringVar(value='聊天模块：已停止'); self.qq=tk.StringVar(value='QQ：未检查')
        self.stats=tk.StringVar(value='已回复 0 · 失败 0 · 跳过 0 · 送达未确认 0')
        keys=('relay_url','relay_key','ai_url','ai_key','model','system_prompt','data_dir')
        self.fields={k:tk.StringVar(value=str(getattr(settings,k))) for k in keys}
        self.entries={}; self.controls=[]
        outer=ttk.Frame(root,padding=18); outer.pack(fill='both',expand=True)
        ttk.Label(outer,text='QQ AI 聊天',font=('Microsoft YaHei UI',19,'bold')).pack(anchor='w')
        ttk.Label(outer,text='直接收发 · 理解用途 · 结合上下文回应',foreground='#596579').pack(anchor='w',pady=(4,14))
        self.tabs=ttk.Notebook(outer); self.tabs.pack(fill='both',expand=True)
        config=ttk.Frame(self.tabs,padding=16); run=ttk.Frame(self.tabs,padding=16)
        self.tabs.add(config,text='连接配置'); self.tabs.add(run,text='运行状态')
        config.columnconfigure(1,weight=1)
        labels=[('relay_url','中转 API 地址'),('relay_key','中转 API 密钥'),('ai_url','Cockpit API 地址'),
                ('ai_key','Cockpit API 密钥'),('model','模型'),('system_prompt','系统提示词'),('data_dir','聊天数据目录')]
        for row,(key,label) in enumerate(labels):
            ttk.Label(config,text=label).grid(row=row,column=0,sticky='w',pady=7,padx=(0,14))
            entry=ttk.Entry(config,textvariable=self.fields[key],show='●' if key in ('relay_key','ai_key') else '')
            entry.grid(row=row,column=1,sticky='ew',pady=7); self.entries[key]=entry; self.controls.append(entry)
        buttons=ttk.Frame(config); buttons.grid(row=7,column=0,columnspan=2,sticky='w',pady=12)
        for label,command in [('测试中转',lambda:self.test('relay')),('测试 AI',lambda:self.test('ai')),('保存配置',self.save)]:
            b=ttk.Button(buttons,text=label,command=command); b.pack(side='left',padx=(0,10)); self.controls.append(b)
        b=ttk.Checkbutton(config,text='记住密钥（当前 Windows 用户加密保存）',variable=self.remember)
        b.grid(row=8,column=0,columnspan=2,sticky='w',pady=5); self.controls.append(b)
        ttk.Label(config,text='中转密钥：在QQ中转窗口复制。Cockpit密钥：使用Cockpit本地API的密钥。\n消息直接交给AI理解用途；附件只提供名称、类型和大小，不读取文件正文。',
                  foreground='#596579',wraplength=740,justify='left').grid(row=9,column=0,columnspan=2,sticky='w',pady=12)
        ttk.Label(run,textvariable=self.status,font=('Microsoft YaHei UI',13,'bold')).pack(anchor='w')
        ttk.Label(run,textvariable=self.qq).pack(anchor='w',pady=8)
        ttk.Label(run,textvariable=self.stats).pack(anchor='w',pady=8)
        buttons=ttk.Frame(run); buttons.pack(fill='x',pady=12)
        self.start_button=ttk.Button(buttons,text='启动聊天',command=self.start); self.start_button.pack(side='left',padx=(0,10))
        self.stop_button=ttk.Button(buttons,text='停止聊天',command=self.stop); self.stop_button.pack(side='left')
        ttk.Label(run,text='直接说话即可；兼容 /chat 正文。说“画一只猫”或 /image 描述生成图片。\n说“查看情感记忆”查看摘要，“清除情感记忆”重置摘要和近期上下文。\n原始消息保留在中转；归档、转发等任务需要实际业务模块接入。',
                  wraplength=740,justify='left').pack(anchor='w',pady=12)
        self.log=tk.Text(run,height=10,state='disabled',wrap='word',font=('Consolas',10)); self.log.pack(fill='both',expand=True)
        ttk.Label(outer,textvariable=self.notice,wraplength=820).pack(anchor='w',pady=(10,0))
        root.protocol('WM_DELETE_WINDOW',self.close); self._poll()

    def settings(self):
        values={k:v.get() if k in ('relay_key','ai_key') else v.get().strip() for k,v in self.fields.items()}
        directory=Path(values.pop('data_dir')).expanduser().resolve()
        if directory.suffix.lower() in ('.sqlite','.json') or directory==self.config_path:
            raise ValueError('聊天数据目录必须填写目录路径')
        settings=ChatSettings(directory,identity_map=self.identity_map,**values); settings.validate(credentials=False)
        return settings

    def save(self):
        try:
            save_settings(self.config_path,self.settings(),self.remember.get()); self.notice.set('聊天配置已保存')
        except ValueError as exc: self.notice.set(str(exc))
        except Exception as exc: self.notice.set('保存失败：'+type(exc).__name__)

    def start(self):
        try:
            settings=self.settings(); settings.validate()
            save_settings(self.config_path,settings,self.remember.get())
            self.runtime.start(settings); self.status.set('聊天模块：正在连接'); self.tabs.select(1)
            self.notice.set('正在启动；就绪后可直接发消息，由AI理解用途并回应')
        except (ValueError,RuntimeError) as exc: self.notice.set(str(exc))
        except Exception as exc: self.notice.set('启动失败：'+type(exc).__name__)

    def stop(self):
        self.runtime.stop()
        if self.check_runtime: self.check_runtime.stop()
        self.notice.set('正在停止，保留读取位置和待确认回复…')

    def test(self,kind):
        if self.check_runtime and self.check_runtime.running: return
        try:
            settings=self.settings(); settings.validate()
            # Reuse only the cancellable thread lifecycle, not the message worker.
            self.check_runtime=ConnectionCheck(kind)
            self.check_runtime.start(settings); self.notice.set('正在测试连接…')
        except ValueError as exc: self.notice.set(str(exc))

    def _log(self,value):
        self.log.configure(state='normal'); self.log.insert('end',str(value)+'\n')
        if int(self.log.index('end-1c').split('.')[0])>200: self.log.delete('1.0','2.0')
        self.log.see('end'); self.log.configure(state='disabled')

    def _poll(self):
        for kind,value in self.runtime.drain():
            if kind=='state': self.status.set('聊天模块：'+STATES.get(value,value))
            elif kind=='qq': self.qq.set('QQ：'+{'online':'在线','connecting':'连接中','reconnecting':'重连中'}.get(value,value))
            elif kind=='stats': self.stats.set(f"已回复 {value.get('sent',0)} · 失败 {value.get('failed',0)} · 跳过 {value.get('skipped',0)} · 未确认 {value.get('unknown',0)}")
            elif kind in ('error','log'):
                message=ERRORS.get(value,value); self._log(message); self.notice.set(message)
            elif kind=='finished' and not self.status.get().endswith(STATES['paused']): self.status.set('聊天模块：已停止')
        if self.check_runtime:
            for kind,value in self.check_runtime.drain():
                if kind in ('log','error'): self.notice.set(ERRORS.get(value,value))
        busy=self.runtime.running or bool(self.check_runtime and self.check_runtime.running)
        for control in self.controls: control.configure(state='disabled' if busy or self.closing else 'normal')
        self.start_button.configure(state='disabled' if busy or self.closing else 'normal')
        self.stop_button.configure(state='normal' if busy and not self.closing else 'disabled')
        if self.closing and not busy: self.root.destroy(); return
        self.poll_id=self.root.after(100,self._poll)

    def close(self):
        if self.closing: return
        self.closing=True; self.stop()
        if not self.runtime.running and not (self.check_runtime and self.check_runtime.running):
            if self.poll_id: self.root.after_cancel(self.poll_id)
            self.root.destroy()


class ConnectionCheck(ChatRuntime):
    def __init__(self,kind): super().__init__(); self.kind=kind

    async def _run(self,settings):
        self._loop=asyncio.get_running_loop()
        self._task=asyncio.create_task((check_relay if self.kind=='relay' else check_ai)(settings))
        if self._stop.is_set(): self._task.cancel()
        self.emit('log',await self._task)


def main(argv=None):
    from .cli import default_config
    parser=argparse.ArgumentParser(description='QQ AI 聊天：独立 Cockpit 聊天桌面模块')
    parser.add_argument('--config',type=Path,default=default_config()); args=parser.parse_args(argv)
    root=tk.Tk(); ChatDesktop(root,args.config); root.mainloop()
    return 0
