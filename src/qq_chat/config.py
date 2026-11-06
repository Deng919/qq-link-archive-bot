"""Standalone chat settings; optional Windows user-bound secret storage."""
import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ChatSettings:
    data_dir: Path
    relay_url: str = 'http://127.0.0.1:17860'
    relay_key: str = field(default='', repr=False)
    ai_url: str = 'http://127.0.0.1:62406/v1'
    ai_key: str = field(default='', repr=False)
    model: str = 'gpt-6.1-sol'
    system_prompt: str = '你在QQ中，以星宫六喰的风格交流：轻古风，自称六儿，但不用每句话都称呼用户；称呼只在自然、亲昵或需要强调时使用。温和而有自己的判断。先回应用户的实际内容，日常回答简洁；认真问题准确作答，不编造记忆或已经执行的操作。'

    def validate(self, credentials=True):
        for name, value in (('中转',self.relay_url), ('Cockpit',self.ai_url)):
            u = urlsplit(value)
            local = u.hostname in ('localhost','127.0.0.1','::1')
            if (not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment
                    or (name == '中转' and (not local or u.scheme != 'http' or u.path not in ('','/')))
                    or (name == 'Cockpit' and not (u.scheme == 'https' or (local and u.scheme == 'http')))):
                raise ValueError(name+'地址不合法：中转须为本机HTTP，Cockpit须为本机HTTP或HTTPS，地址不含凭据或查询参数')
            try: u.port
            except ValueError: raise ValueError(name+'端口无效') from None
        for name,key in (('中转',self.relay_key),('Cockpit',self.ai_key)):
            if (credentials and not key) or (key and (len(key)>4096 or any(not 33<=ord(c)<=126 for c in key))):
                raise ValueError(name+'密钥不能为空，且只能包含无空白的可见ASCII字符')
        if self.relay_key and not 24 <= len(self.relay_key) <= 256:
            raise ValueError('中转密钥长度须为24至256字符')
        if not self.model.strip() or len(self.model)>200 or not self.system_prompt.strip() or len(self.system_prompt)>8000:
            raise ValueError('请填写模型和系统提示词（提示词不超过8000字）')


def protect(data, decrypt=False):
    if os.name != 'nt': raise ValueError('仅Windows支持记住密钥')
    class Blob(ctypes.Structure):
        _fields_ = [('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p]; kernel.LocalFree.restype=ctypes.c_void_p
    buffer=ctypes.create_string_buffer(data)
    source=Blob(len(data),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte))); target=Blob()
    fn=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    fn.restype=wintypes.BOOL
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):
        raise ValueError('当前Windows用户无法读取或保存加密密钥，请重新输入')
    try: return ctypes.string_at(target.data,target.size)
    finally: kernel.LocalFree(target.data)


def load_settings(path):
    path=Path(path).resolve()
    if not path.exists(): return ChatSettings(path.parent),False
    try:
        if path.stat().st_size>65536: raise ValueError()
        data=json.loads(path.read_text(encoding='utf-8'))
        remember=bool(data.get('protected_secrets'))
        secrets=json.loads(protect(base64.b64decode(data['protected_secrets'],validate=True),True)) if remember else {}
        names=('relay_url','ai_url','model','system_prompt')
        values={k:data[k] for k in names if k in data}
        values.update({k:secrets.get(k,'') for k in ('relay_key','ai_key')})
        if any(not isinstance(v,str) for v in values.values()): raise ValueError()
        directory=data.get('data_dir',str(path.parent))
        if not isinstance(directory,str): raise ValueError()
        settings=ChatSettings(Path(directory).resolve(),**values); settings.validate(credentials=False)
        return settings,remember
    except Exception: raise ValueError('聊天配置无法读取，请重新填写；原文件保持不变') from None


def save_settings(path,settings,remember=False):
    settings.validate(credentials=False)
    data={k:getattr(settings,k) for k in ('relay_url','ai_url','model','system_prompt')}
    data.update(version=1,data_dir=str(settings.data_dir))
    if remember:
        data['protected_secrets']=base64.b64encode(protect(json.dumps({
            'relay_key':settings.relay_key,'ai_key':settings.ai_key}).encode())).decode('ascii')
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix='.chat-settings-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump(data,f,ensure_ascii=False,indent=2)
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)
