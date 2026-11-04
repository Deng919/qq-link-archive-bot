"""CLI entrypoint; offline commands need neither QQ credentials nor AI."""
import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import asdict, replace
import json
import logging
import os
from pathlib import Path
import sys
import uuid

from . import ArchiveService, Store
from .ai import AIEnricher
from .bot import Bot, Pairing
from .config import Settings
from .qq import Gateway, QQClient


@contextmanager
def instance_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = open(path, 'a+b')
    locked = False
    try:
        file.seek(0, 2)
        if file.tell() == 0:
            file.write(b'0')
            file.flush()
        file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            raise RuntimeError('该数据库已有机器人实例运行') from None
        yield
    finally:
        if locked:
            file.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_UN)
        file.close()


def build_service(settings):
    ai = AIEnricher(settings.ai_base_url, settings.ai_model, settings.ai_key) if settings.ai_base_url else None
    return ArchiveService(Store(settings.db_path), ai=ai)


async def run_bot(settings, pair):
    settings.require_qq()
    with instance_lock(settings.db_path.with_suffix('.run.lock')):
        service = build_service(settings)
        with service.store.connect() as db:
            has_allowed = db.execute('SELECT 1 FROM allowed_users LIMIT 1').fetchone() is not None
        if not pair and not settings.allowed and not has_allowed:
            raise ValueError('首次运行请使用 run --pair，在 QQ 单聊中完成绑定')
        pairing = Pairing() if pair else None
        if pairing:
            print(f'仅在你自己的 QQ 单聊中发送：绑定 {pairing.code}\n配对码10分钟内有效且只能使用一次，请勿转发。', flush=True)
        print(f'归档数据库：{settings.db_path}', flush=True)
        qq = QQClient(settings.app_id, settings.app_secret)
        bot = Bot(service, qq, allowed=settings.allowed, pairing=pairing)
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(Gateway(qq, bot).run())
                tasks.create_task(bot.worker())
                tasks.create_task(bot.enrich_worker())
        finally:
            await qq.close()


async def online_doctor(settings):
    settings.require_qq()
    qq = QQClient(settings.app_id, settings.app_secret)
    try:
        await qq.token()
        await qq.gateway()
    finally:
        await qq.close()


def parser():
    p = argparse.ArgumentParser(description='QQ 链接归档机器人（独立本地数据库）')
    p.add_argument('--db', type=Path, help='SQLite 数据库路径，也可配置 QQ_ARCHIVE_DB')
    commands = p.add_subparsers(dest='command', required=True)
    gui = commands.add_parser('gui', help='打开桌面管理窗口')
    gui.add_argument('--config', type=Path, help='桌面配置路径')
    run = commands.add_parser('run', help='连接 QQ 并接收单聊链接')
    run.add_argument('--pair', action='store_true', help='启用10分钟一次性绑定')
    doctor = commands.add_parser('doctor', help='只读检查配置，不发送消息')
    doctor.add_argument('--online', action='store_true', help='实际验证 token 和 gateway，不发送消息')
    add = commands.add_parser('add', help='离线保存链接')
    add.add_argument('urls', nargs='+')
    add.add_argument('--note', default='')
    add.add_argument('--owner', default='local')
    add.add_argument('--enrich', action='store_true', help='同时抓取公开页面并整理')
    for name in ('list', 'search', 'export', 'retry'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--owner', help='筛选归档用户，默认本机管理员可看全部')
        if name == 'search':
            cmd.add_argument('query')
        if name == 'retry':
            cmd.add_argument('--enrich', action='store_true', help='立即整理最多20条等待记录')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == 'gui':
        from .desktop import main as desktop_main
        return desktop_main(['--config', str(args.config)] if args.config else [])
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    for name in ('httpx', 'httpcore', 'websockets'):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
        if args.db:
            settings = replace(settings, db_path=args.db.expanduser().resolve())
        if args.command == 'doctor':
            if args.online:
                asyncio.run(online_doctor(settings))
            print(json.dumps({'database': str(settings.db_path), 'database_exists': settings.db_path.exists(), 'app_id_configured': bool(settings.app_id), 'app_secret_configured': bool(settings.app_secret), 'configured_allowlist_count': len(settings.allowed), 'ai_enabled': bool(settings.ai_base_url), 'online_api_verified': bool(args.online)}, ensure_ascii=False))
        elif args.command == 'run':
            asyncio.run(run_bot(settings, args.pair))
        else:
            service = build_service(settings)
            if args.command == 'add':
                result = service.ingest(args.owner, 'cli-' + uuid.uuid4().hex, args.note + '\n' + '\n'.join(args.urls))
                if args.enrich:
                    service.enrich_pending(args.owner)
                    result = replace(result, items=[service.store.get(args.owner, i['id']) for i in result.items])
                output = asdict(result)
            elif args.command == 'list':
                output = service.store.list(args.owner)
            elif args.command == 'search':
                output = service.store.search(args.owner, args.query)
            elif args.command == 'export':
                print(service.store.export(args.owner), end='')
                return 0
            else:
                output = {'retried_links': service.store.retry(args.owner)}
                if args.enrich:
                    output['processed_links'] = service.enrich_pending(args.owner, 20)
            print(json.dumps(output, ensure_ascii=False))
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(f'操作失败 ({type(exc).__name__})，请检查路径、权限和运行环境', file=sys.stderr)
        return 1
