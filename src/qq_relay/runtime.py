"""Single lifecycle for desktop and CLI, including synchronous worker shutdown."""
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import queue
import threading
import time
from aiohttp import web
from .api import create_app
from .qq import QQClient, Gateway, QQError
from .service import Relay
from .store import RelayError
from .wechat import HttpWeChatProvider
from .snowluma import SnowLumaProvider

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


def safe_error(exc):
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions: exc = exc.exceptions[0]
    if isinstance(exc, QQError): return str(exc)
    if isinstance(exc, RelayError):
        if exc.code == 'account_data_conflict': return '此目录属于其他 QQ AppID，请为新机器人选择独立传输数据目录'
        return '中转错误：' + exc.code
    if isinstance(exc, OSError) and getattr(exc, 'winerror', 0) == 10048:
        return '本机 API 端口已占用，请更换端口'
    return f'操作未完成 ({type(exc).__name__})，请检查配置、端口、网络和文件权限'


class Runtime:
    def __init__(self, *, qq_factory=QQClient, gateway_factory=Gateway):
        self.qq_factory, self.gateway_factory = qq_factory, gateway_factory
        self._events = queue.Queue(maxsize=200)
        self._thread = self._loop = self._stop_async = self._relay = None
        self._stop_requested = threading.Event()
        self.pairing_command = self.api_url = ''

    @property
    def running(self): return self._thread is not None and self._thread.is_alive()

    def _emit(self, kind, value=''):
        try: self._events.put_nowait((kind, value))
        except queue.Full:
            try: self._events.get_nowait()
            except queue.Empty: pass
            self._events.put_nowait((kind, value))

    def drain(self):
        events = []
        while True:
            try: events.append(self._events.get_nowait())
            except queue.Empty: return events

    def start(self, settings, pair=True):
        if self.running: raise RuntimeError('服务正在运行或停止中')
        settings.validate()
        self.drain()
        self._stop_requested.clear()
        self._thread = threading.Thread(target=self._thread_main, args=(settings, pair), name='QQRelayRuntime', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_requested.set()
        if self._loop and self._stop_async:
            try: self._loop.call_soon_threadsafe(self._stop_async.set)
            except RuntimeError: pass

    def request_pairing(self):
        if self._loop and self.running:
            try: self._loop.call_soon_threadsafe(self._new_pairing)
            except RuntimeError: pass

    def _new_pairing(self):
        if not self._relay or self._stop_requested.is_set(): return
        self._relay.enable_pairing()
        self.pairing_command = '/relay-bind ' + self._relay.pair_code
        self._emit('pairing', self.pairing_command)

    def run(self, settings, pair=True):
        """Blocking CLI runner. Lock also covers asyncio's executor shutdown."""
        settings.validate()
        with instance_lock(settings.db_path.with_suffix('.run.lock')):
            asyncio.run(self._run(settings, pair))

    def _thread_main(self, settings, pair):
        try: self.run(settings, pair)
        except Exception as exc: self._emit('error', safe_error(exc))
        finally:
            self._loop = self._stop_async = self._relay = None
            self.pairing_command = self.api_url = ''
            self._emit('pairing', '')
            self._emit('api', '')
            self._emit('status', 'stopped')

    async def _watch(self):
        while True:
            relay = self._relay
            if self.pairing_command and (not relay.pair_code or time.monotonic() >= relay.pair_until):
                bound = not relay.pair_code
                relay.pair_code = self.pairing_command = ''
                self._emit('pairing', '')
                self._emit('bound' if bound else 'pairing_expired')
            self._emit('stats', relay.status())
            await asyncio.sleep(.5)

    async def _run(self, settings, pair):
        self._loop = asyncio.get_running_loop()
        self._stop_async = asyncio.Event()
        if self._stop_requested.is_set(): self._stop_async.set()
        qq = self.qq_factory(settings.app_id, settings.app_secret)
        runner = None
        wechat = None
        personal = None
        try:
            wechat = HttpWeChatProvider(settings.wechat_url, settings.wechat_key) if settings.wechat_url else None
            personal = SnowLumaProvider(settings) if settings.personal_qq_url else None
            self._relay = Relay(settings, qq, wechat=wechat, personal_qq=personal)
            self._relay.store.recover()
            self._relay.files.recover()
            self._relay.files.cleanup()
            if pair: self._new_pairing()
            else: self._relay.pair_code = ''
            runner = web.AppRunner(create_app(self._relay), access_log=None, shutdown_timeout=1)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', settings.port)
            await site.start()
            self.api_url = 'http://127.0.0.1:' + str(site._server.sockets[0].getsockname()[1])
            self._emit('api', self.api_url)
            def on_status(state, detail=''):
                self._relay.qq_state = state
                self._emit('status', state)
                if detail: self._emit('log', detail)
            async with asyncio.TaskGroup() as group:
                coroutines = [self.gateway_factory(qq, self._relay, on_status=on_status).run(),
                    self._relay.sender('qq'), self._relay.file_worker(), self._relay.maintenance(), self._watch()]
                if wechat is not None: coroutines.extend([self._relay.wechat_pump(),self._relay.sender('wechat')])
                if personal is not None: coroutines.extend([self._relay.personal_qq_pump(),self._relay.sender('qq_personal')])
                tasks = [group.create_task(coro) for coro in coroutines]
                await self._stop_async.wait()
                for task in tasks: task.cancel()
        finally:
            if runner: await runner.cleanup()
            if wechat is not None: await wechat.close()
            if personal is not None: await personal.close()
            await qq.close()


