"""Desktop preferences with optional per-user Windows DPAPI secret storage."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile

from .config import Settings


def _protect(data: bytes, decrypt=False) -> bytes:
    if os.name != 'nt':
        raise RuntimeError('当前系统不支持记住密钥，请仅在本次窗口使用')
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    func = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    func.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    func.restype = wintypes.BOOL
    if not func(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError('无法读取或保存当前 Windows 用户的加密密钥，请重新输入')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


def load_preferences(path, *, require_api_key=False):
    path = Path(path).resolve()
    if not path.exists():
        if require_api_key: raise ValueError('命令行运行请设置 QQ_RELAY_API_KEY，或在桌面勾选记住密钥后保存配置')
        return Settings(path.parent), False
    try:
        if path.stat().st_size > 65536: raise ValueError()
        data = json.loads(path.read_text(encoding='utf-8'))
        saved = {}
        remember = bool(data.get('protected_secrets'))
        if remember:
            saved = json.loads(_protect(base64.b64decode(data['protected_secrets'], validate=True), True))
        if not isinstance(data.get('app_id', ''), str) or not isinstance(data.get('allowed', []), list): raise ValueError()
        if any(not isinstance(v, str) for v in data.get('allowed', [])): raise ValueError()
        if not isinstance(data.get('wechat_allowed', []), list) or any(not isinstance(v,str) for v in data.get('wechat_allowed', [])): raise ValueError()
        if not isinstance(data.get('personal_qq_allowed', []), list): raise ValueError()
        if any(not isinstance(saved.get(k, ''), str) for k in ('app_secret', 'api_key', 'wechat_key', 'personal_qq_key')): raise ValueError()
        # Version 1 is archive config: migrate credentials/allowlist, never its DB/AI.
        values = {} if data.get('version') != 2 else {k: data[k] for k in (
            'port', 'file_limit', 'file_quota', 'retention_days', 'event_bytes', 'reply_seconds', 'wechat_url', 'personal_qq_url', 'personal_qq_account') if k in data}
        if any(type(values[k]) is not int for k in values if k not in ('wechat_url','personal_qq_url','personal_qq_account')): raise ValueError()
        directory = data.get('data_dir') if data.get('version') == 2 else None
        if directory is not None and not isinstance(directory, str): raise ValueError()
        settings = Settings(Path(directory).resolve() if directory else path.parent,
            app_id=data.get('app_id', ''), app_secret=saved.get('app_secret', ''),
            allowed=tuple(data.get('allowed', [])), wechat_allowed=tuple(data.get('wechat_allowed', [])),
            wechat_key=saved.get('wechat_key', ''), personal_qq_key=saved.get('personal_qq_key',''),
            personal_qq_allowed=tuple(data.get('personal_qq_allowed', [])), **values)
        if saved.get('api_key'):
            from dataclasses import replace
            settings = replace(settings, api_key=saved['api_key'])
        settings.validate(qq=False, require_wechat_key=False)
    except Exception:
        raise ValueError('配置无法读取，请重新填写；原文件保持不变') from None
    if require_api_key and not saved.get('api_key'):
        raise ValueError('命令行运行请设置 QQ_RELAY_API_KEY，或在桌面勾选记住密钥后保存配置')
    return settings, remember


def save_preferences(path, settings, remember=False):
    settings.validate(qq=False, require_wechat_key=False)
    data = {'version': 2, 'app_id': settings.app_id, 'data_dir': str(settings.data_dir), 'allowed': list(settings.allowed)}
    for name in ('port', 'file_limit', 'file_quota', 'retention_days', 'event_bytes', 'reply_seconds'):
        data[name] = getattr(settings, name)
    data['wechat_url'] = settings.wechat_url
    data['wechat_allowed'] = list(settings.wechat_allowed)
    for name in ('personal_qq_url','personal_qq_account'): data[name]=getattr(settings,name)
    data['personal_qq_allowed']=list(settings.personal_qq_allowed)
    if remember:
        data['protected_secrets'] = base64.b64encode(_protect(json.dumps({
            'app_secret': settings.app_secret, 'api_key': settings.api_key,
            'wechat_key': settings.wechat_key, 'personal_qq_key':settings.personal_qq_key}).encode())).decode('ascii')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.relay-settings-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


