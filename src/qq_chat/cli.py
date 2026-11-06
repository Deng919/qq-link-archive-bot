"""CLI entry for the standalone Cockpit chat module."""
import argparse
import asyncio
from dataclasses import replace
import os
from pathlib import Path

from .config import load_settings


def default_config(): return Path.cwd()/'data'/'chat'/'settings.json'


def configured(path):
    settings,_=load_settings(path)
    values={field:os.environ[env] for field,env in (
        ('relay_key','QQ_CHAT_RELAY_KEY'),('ai_key','COCKPIT_API_KEY'),
        ('ai_url','QQ_CHAT_AI_URL'),('model','QQ_CHAT_MODEL')) if os.environ.get(env)}
    settings=replace(settings,**values); settings.validate()
    return settings


def main(argv=None):
    parser=argparse.ArgumentParser(description='QQ AI 聊天：独立 Cockpit 聊天模块')
    parser.add_argument('--config',type=Path,default=default_config())
    parser.add_argument('command',choices=('run','check'))
    args=parser.parse_args(argv)
    try:
        settings=configured(args.config)
        from .worker import ChatWorker,check_ai,check_relay
        from .runtime import instance_lock
        async def run():
            if args.command=='check':
                print(await check_relay(settings)); print(await check_ai(settings))
            else:
                return await ChatWorker(settings,lambda kind,value:print(value) if kind in ('error','log') else None).run()
        with instance_lock(settings.data_dir/'chat.run.lock'):
            result=asyncio.run(run())
        return 2 if result is False else 0
    except KeyboardInterrupt: return 0
    except (ValueError,RuntimeError) as exc:
        print(str(exc)); return 2
    except Exception as exc:
        print('聊天模块异常：'+type(exc).__name__); return 2
