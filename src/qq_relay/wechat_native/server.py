"""Run the local native adapter with the relay's authenticated HTTP protocol."""
import argparse
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path
import secrets

from aiohttp import web
from ..api import create_app
from ..config import Settings
from ..preferences import _protect
from ..runtime import instance_lock
from ..service import Relay
from ..channels import ChannelError


class AsyncNative:
    """SQLite and native calls stay on one owning thread; HTTP stays responsive."""
    def __init__(self, executor, backend):
        self.executor=executor;self.backend=backend
        self._status={'enabled':True,'online':True}

    async def call(self, fn, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(self.executor,partial(fn,*args,**kwargs))

    async def send_text(self,*args,**kwargs):
        return await self.call(self.backend.send_text,*args,**kwargs)

    async def send_file(self,*args,**kwargs):
        return await self.call(self.backend.send_file,*args,**kwargs)

    def status(self):return dict(self._status)


async def serve(config):
    directory=Path(config['data_dir']).resolve()
    directory.mkdir(parents=True,exist_ok=True)
    key_path=directory/'bridge-key.dpapi'
    if key_path.exists():key=_protect(key_path.read_bytes(),True).decode('ascii')
    else:
        key=secrets.token_urlsafe(32);key_path.write_bytes(_protect(key.encode()))
    pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='WeChatNativeOwner')
    runner=None;backend=None
    try:
        from .backend import NativeBackend
        backend=await asyncio.get_running_loop().run_in_executor(pool,partial(NativeBackend,directory,
            config['expected_nickname'],config['target_nickname']))
        native=AsyncNative(pool,backend)
        settings=Settings(directory,api_key=key,port=config.get('port',17861),
            wechat_allowed=(backend.peer,),reply_seconds=3600)
        relay=Relay(settings,None,wechat=native)
        relay.store.recover();relay.files.recover();relay.files.cleanup()
        await native.call(backend.attach_store,relay.store)
        async def poll():
            while True:
                try:
                    await native.call(backend.poll_store,relay.store)
                    native._status={'enabled':True,'online':True}
                    relay.changed.set()
                except Exception:
                    native._status={'enabled':True,'online':False,'error':'account_or_reader_unavailable'}
                await asyncio.sleep(1)
        runner=web.AppRunner(create_app(relay),access_log=None,shutdown_timeout=1)
        await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',settings.port);await site.start()
        status={'url':'http://127.0.0.1:'+str(site._server.sockets[0].getsockname()[1]),
                'key_file':str(key_path),'pid':__import__('os').getpid()}
        (directory/'bridge-status.json').write_text(json.dumps(status),encoding='utf-8')
        print(json.dumps({'state':'listening','url':status['url']}),flush=True)
        async with asyncio.TaskGroup() as group:
            group.create_task(poll());group.create_task(relay.sender('wechat'))
            group.create_task(relay.maintenance())
            await asyncio.Future()
    finally:
        if runner:await runner.cleanup()
        if backend:await asyncio.get_running_loop().run_in_executor(pool,backend.close)
        pool.shutdown(wait=True,cancel_futures=True)


def main():
    parser=argparse.ArgumentParser(description='Local Weixin 4.2.0.53 native adapter')
    parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args()
    try:
        config=json.loads(args.config.read_text(encoding='utf-8'))
        with instance_lock(Path(config['data_dir'])/'bridge.run.lock'):
            asyncio.run(serve(config))
    except KeyboardInterrupt:return 130
    except Exception as exc:
        print(json.dumps({'state':'stopped','error':type(exc).__name__}),flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
