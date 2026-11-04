"""Source and PyInstaller GUI entry. Errors are visible even with pythonw."""
from pathlib import Path
import sys

if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))

try:
    from qq_link_archive.desktop import main
    raise SystemExit(main())
except Exception as exc:
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f'桌面界面未能启动 ({type(exc).__name__})。请检查 Python 环境或重新生成桌面包。', 'QQ 链接归档机器人', 0x10)
    else:
        raise
