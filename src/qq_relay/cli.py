import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from .preferences import load_preferences
from .runtime import Runtime, safe_error


def default_config():
    home = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
    return home / 'data' / 'desktop-settings.json'


def main(argv=None):
    parser = argparse.ArgumentParser(description='QQ 通信中转：QQ C2C ↔ 本机 HTTP API')
    parser.add_argument('--config', type=Path, default=default_config())
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('gui', help='桌面配置与启停')
    run = commands.add_parser('run', help='启动中转服务')
    run.add_argument('--pair', action='store_true', help='生成一次性绑定命令')
    doctor = commands.add_parser('doctor', help='检查配置，不发送消息')
    doctor.add_argument('--online', action='store_true', help='验证 QQ token 与 gateway')
    args = parser.parse_args(argv)
    try:
        if args.command == 'gui':
            from .desktop import main as desktop
            return desktop(['--config', str(args.config)])
        config, _ = load_preferences(args.config)
        config = replace(config, app_id=os.getenv('QQ_BOT_APP_ID') or config.app_id,
            app_secret=os.getenv('QQ_BOT_APP_SECRET') or config.app_secret,
            api_key=os.getenv('QQ_RELAY_API_KEY') or config.api_key)
        if args.command == 'doctor':
            if args.online:
                import asyncio
                from .qq import QQClient
                config.validate()
                async def check():
                    qq = QQClient(config.app_id, config.app_secret)
                    try:
                        await qq.token(); await qq.gateway()
                    finally: await qq.close()
                asyncio.run(check())
            print(json.dumps({'data_dir': str(config.data_dir), 'app_id_configured': bool(config.app_id),
                'app_secret_configured': bool(config.app_secret), 'online_verified': args.online, 'port': config.port}, ensure_ascii=False))
            return 0
        # Console diagnostics omit API secrets and raw events; pairing command is deliberate local control output.
        class Console(Runtime):
            def _emit(self, kind, value=''):
                if kind in ('pairing', 'api', 'status', 'error', 'log', 'bound'):
                    print(kind + ': ' + str(value), flush=True)
        if not os.getenv('QQ_RELAY_API_KEY') and not load_preferences(args.config)[1]:
            raise ValueError('命令行运行请设置 QQ_RELAY_API_KEY，或在桌面勾选记住密钥后保存配置')
        Console().run(config, args.pair)
        return 0
    except KeyboardInterrupt: return 130
    except ValueError as exc:
        print(str(exc), file=sys.stderr); return 2
    except Exception as exc:
        print(safe_error(exc), file=sys.stderr); return 1
