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


def load_preferences(path: str | Path) -> tuple[Settings, bool]:
    path = Path(path)
    if not path.exists():
        return Settings(path.parent / 'archive.sqlite'), False
    try:
        if path.stat().st_size > 65536:
            raise ValueError()
        data = json.loads(path.read_text(encoding='utf-8'))
        secrets = {}
        remember = bool(data.get('protected_secrets'))
        if remember:
            secrets = json.loads(_protect(base64.b64decode(data['protected_secrets'], validate=True), True))
        fields = ['app_id', 'database', 'ai_base_url', 'ai_model']
        if any(not isinstance(data.get(k, ''), str) for k in fields) or not isinstance(data.get('allowed', []), list):
            raise ValueError()
        allowed = data.get('allowed', [])
        if any(not isinstance(v, str) for v in allowed):
            raise ValueError()
        if any(not isinstance(secrets.get(k, ''), str) for k in ('app_secret', 'ai_key')):
            raise ValueError()
        return Settings(Path(data.get('database') or path.parent / 'archive.sqlite').resolve(), data.get('app_id', ''), secrets.get('app_secret', ''), tuple(allowed), data.get('ai_base_url', ''), data.get('ai_model', ''), secrets.get('ai_key', '')), remember
    except Exception:
        raise ValueError('桌面配置无法读取，请重新填写；原始归档数据库未改动') from None


def save_preferences(path: str | Path, settings: Settings, remember=False):
    data = {'version': 1, 'database': str(settings.db_path), 'app_id': settings.app_id,
            'allowed': list(settings.allowed), 'ai_base_url': settings.ai_base_url, 'ai_model': settings.ai_model}
    if remember:
        secrets = json.dumps({'app_secret': settings.app_secret, 'ai_key': settings.ai_key}).encode()
        data['protected_secrets'] = base64.b64encode(_protect(secrets)).decode('ascii')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.desktop-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
