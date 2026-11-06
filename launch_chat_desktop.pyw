"""Standalone source/PyInstaller chat desktop entry."""
from pathlib import Path
import sys

if not getattr(sys,'frozen',False):
    sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))

try:
    from qq_chat.desktop import main
    raise SystemExit(main())
except Exception as exc:
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,'聊天界面未能启动 ('+type(exc).__name__+')。请检查Python环境或重新生成桌面包。','QQ AI 聊天',0x10)
    else: raise
