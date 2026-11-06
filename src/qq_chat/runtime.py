"""One cancellable chat worker per independently locked chat directory."""
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import queue
import threading

from .worker import ChatWorker


@contextmanager
def instance_lock(path):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    file=path.open('a+b'); locked=False
    try:
        file.seek(0,2)
        if file.tell()==0: file.write(b'0'); file.flush()
        file.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
            locked=True
        except OSError: raise RuntimeError('此聊天数据目录已有模块运行') from None
        yield
    finally:
        if locked:
            file.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(file.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(file,fcntl.LOCK_UN)
        file.close()


class ChatRuntime:
    def __init__(self):
        self._thread=self._loop=self._task=None
        self._stop=threading.Event(); self._events=queue.Queue(maxsize=200)

    @property
    def running(self): return self._thread is not None and self._thread.is_alive()

    def emit(self,kind,value=''):
        try: self._events.put_nowait((kind,value))
        except queue.Full:
            try: self._events.get_nowait()
            except queue.Empty: pass
            self._events.put_nowait((kind,value))

    def drain(self):
        result=[]
        while True:
            try: result.append(self._events.get_nowait())
            except queue.Empty: return result

    def start(self,settings):
        if self.running: raise RuntimeError('聊天模块正在运行或停止中')
        settings.validate(); self.drain(); self._stop.clear()
        self._thread=threading.Thread(target=self._main,args=(settings,),daemon=True,name='CockpitChat')
        self._thread.start()

    def stop(self):
        self._stop.set()
        loop=self._loop; task=self._task
        if loop and task:
            try: loop.call_soon_threadsafe(task.cancel)
            except RuntimeError: pass

    async def _run(self,settings):
        self._loop=asyncio.get_running_loop()
        self._task=asyncio.create_task(ChatWorker(settings,self.emit).run())
        if self._stop.is_set(): self._task.cancel()
        await self._task

    def _main(self,settings):
        try:
            with instance_lock(settings.data_dir/'chat.run.lock'):
                asyncio.run(self._run(settings))
        except asyncio.CancelledError: pass
        except RuntimeError as exc: self.emit('error',str(exc))
        except Exception as exc: self.emit('error','聊天模块异常：'+type(exc).__name__)
        finally:
            self._loop=self._task=None
            self.emit('finished','')
