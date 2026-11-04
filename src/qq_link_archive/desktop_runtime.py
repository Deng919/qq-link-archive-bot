"""One background asyncio runner; all GUI updates are delivered through a queue."""
import asyncio
import queue
import threading
import time

from .bot import Bot, Pairing
from .cli import build_service, instance_lock
from .qq import Gateway, QQClient, QQError


def safe_error(exc):
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    if isinstance(exc, QQError):
        return str(exc)
    return f'操作未完成 ({type(exc).__name__})，请检查配置、网络和文件权限'


class DesktopRuntime:
    def __init__(self, *, qq_factory=QQClient, gateway_factory=Gateway):
        self.qq_factory, self.gateway_factory = qq_factory, gateway_factory
        self._events = queue.Queue(maxsize=200)
        self._thread = None
        self._loop = None
        self._stop_async = None
        self._stop_requested = threading.Event()
        self._bot = None
        self._pairing = None
        self.pairing_command = ''

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def _emit(self, kind, value=''):
        try:
            self._events.put_nowait((kind, value))
        except queue.Full:
            try:
                self._events.get_nowait()
            except queue.Empty:
                pass
            self._events.put_nowait((kind, value))

    def drain(self):
        events = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events

    def start(self, settings, pair=True):
        if self.running:
            raise RuntimeError('机器人正在运行或停止中，请稍后再启动')
        settings.require_qq()
        self.drain()
        self._stop_requested.clear()
        self._thread = threading.Thread(target=self._thread_main, args=(settings, pair), daemon=True, name='QQArchiveRuntime')
        self._thread.start()

    def stop(self):
        self._stop_requested.set()
        if self._loop and self._stop_async:
            try:
                self._loop.call_soon_threadsafe(self._stop_async.set)
            except RuntimeError:
                pass

    def request_pairing(self):
        if self._loop and self.running:
            self._loop.call_soon_threadsafe(self._new_pairing)

    def _new_pairing(self):
        if self._bot is None or self._stop_requested.is_set():
            return
        self._pairing = Pairing()
        self._bot.pairing = self._pairing
        self.pairing_command = '绑定 ' + self._pairing.code
        self._emit('pairing', self.pairing_command)

    def _thread_main(self, settings, pair):
        try:
            asyncio.run(self._run(settings, pair))
        except Exception as exc:
            self._emit('error', safe_error(exc))
        finally:
            self._loop, self._stop_async, self._bot = None, None, None
            self.pairing_command = ''
            self._pairing = None
            self._emit('pairing', '')
            self._emit('status', 'stopped')

    async def _watch_pairing(self):
        while True:
            if self._pairing and (self._pairing.used or time.monotonic() > self._pairing.expires_at):
                used = self._pairing.used
                self._pairing = None
                self._bot.pairing = None
                self.pairing_command = ''
                self._emit('pairing', '')
                self._emit('bound' if used else 'pairing_expired', '')
            await asyncio.sleep(0.2)

    async def _run(self, settings, pair):
        self._loop = asyncio.get_running_loop()
        self._stop_async = asyncio.Event()
        if self._stop_requested.is_set():
            self._stop_async.set()
        self._emit('status', 'connecting')
        with instance_lock(settings.db_path.with_suffix('.run.lock')):
            service = build_service(settings)
            qq = self.qq_factory(settings.app_id, settings.app_secret)
            try:
                self._bot = Bot(service, qq, allowed=settings.allowed)
                if pair:
                    self._new_pairing()
                elif not settings.allowed:
                    with service.store.connect() as db:
                        if db.execute('SELECT 1 FROM allowed_users LIMIT 1').fetchone() is None:
                            self._emit('error', '首次使用请勾选启动时生成绑定命令')
                            return
                def on_status(state, detail=''):
                    self._emit('status', state)
                    if detail:
                        self._emit('log', detail)
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(coro) for coro in (
                        self.gateway_factory(qq, self._bot, on_status=on_status).run(),
                        self._bot.worker(), self._bot.enrich_worker(), self._watch_pairing())]
                    await self._stop_async.wait()
                    for task in tasks:
                        task.cancel()
            finally:
                await qq.close()
