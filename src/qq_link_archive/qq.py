"""QQ API v2 and a heartbeat-aware, resumable single-shard gateway."""
import asyncio
from contextlib import suppress
import json
import logging
import random
import time
from urllib.parse import quote, urlsplit

import httpx
import websockets

log = logging.getLogger(__name__)
HELLO_TIMEOUT = 15


class QQError(RuntimeError):
    def __init__(self, status, code=None):
        super().__init__(f'QQ API HTTP={status}, code={code if isinstance(code, int) else "unknown"}')
        self.status, self.code = status, code


class QQClient:
    def __init__(self, app_id, app_secret, *, client=None, retry_delay=1):
        self.app_id, self.app_secret = app_id, app_secret
        self.client = client or httpx.AsyncClient(timeout=15, trust_env=False)
        self.owns_client = client is None
        self.retry_delay = retry_delay
        self.access_token = ''
        self.expires_at = 0
        self.token_lock = asyncio.Lock()

    async def close(self):
        if self.owns_client:
            await self.client.aclose()

    async def _json(self, method, url, **kwargs):
        try:
            async with self.client.stream(method, url, **kwargs) as response:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 65536:
                        raise QQError(response.status_code)
                try:
                    data = json.loads(body)
                except (ValueError, UnicodeError):
                    raise QQError(response.status_code) from None
                if not isinstance(data, dict):
                    raise QQError(response.status_code)
                if response.status_code >= 400 or data.get('code', 0) != 0:
                    raise QQError(response.status_code, data.get('code'))
                return data
        except httpx.HTTPError:
            raise QQError(0) from None

    async def token(self):
        async with self.token_lock:
            if self.access_token and time.monotonic() < self.expires_at - 60:
                return self.access_token
            data = await self._json('POST', 'https://api.bot.qq.com/app/getAppAccessToken', json={'appId': self.app_id, 'clientSecret': self.app_secret})
            token, ttl = data.get('access_token'), data.get('expires_in')
            try:
                ttl = int(ttl)
            except (TypeError, ValueError):
                raise QQError(200) from None
            if not isinstance(token, str) or not token or ttl <= 0:
                raise QQError(200)
            self.access_token, self.expires_at = token, time.monotonic() + ttl
            return token

    async def gateway(self):
        data = await self._json('GET', 'https://api.bot.qq.com/gateway', headers={'Authorization': f'QQBot {await self.token()}'})
        url = data.get('url', '')
        parsed = urlsplit(url)
        if parsed.scheme != 'wss' or not parsed.hostname or not parsed.hostname.endswith('.qq.com'):
            raise QQError(200)
        return url

    async def reply(self, owner, content, msg_id, msg_seq=1):
        if not msg_id:
            raise ValueError('被动回复必须有消息 ID')
        payload = {'content': content, 'msg_type': 0, 'msg_id': msg_id, 'msg_seq': msg_seq}
        for attempt in range(3):
            try:
                data = await self._json('POST', f'https://api.bot.qq.com/v2/users/{quote(owner, safe="")}/messages', headers={'Authorization': f'QQBot {await self.token()}'}, json=payload)
                if not data.get('id'):
                    raise QQError(200)
                return
            except QQError as exc:
                if exc.code == 40054005:  # same msg_id + msg_seq already accepted
                    return
                if exc.status == 401:
                    self.expires_at = 0
                transient = exc.status in (0, 401, 429) or exc.status >= 500
                if attempt == 2 or not transient:
                    raise
                await asyncio.sleep(self.retry_delay * (2 ** attempt))


class Gateway:
    def __init__(self, qq, bot, on_status=None):
        self.qq, self.bot = qq, bot
        self.sequence = None
        self.session_id = None
        self.interval = 45
        self.acknowledged = True
        self.on_status = on_status or (lambda state, detail='': None)

    async def dispatch(self, ws, event):
        op = event.get('op')
        if op == 10:
            self.interval = max(1, min(event.get('d', {}).get('heartbeat_interval', 45000) / 1000, 120))
            self.acknowledged = True
            token = f'QQBot {await self.qq.token()}'
            if self.session_id is not None and self.sequence is not None:
                message = {'op': 6, 'd': {'token': token, 'session_id': self.session_id, 'seq': self.sequence}}
            else:
                message = {'op': 2, 'd': {'token': token, 'intents': 1 << 25, 'shard': [0, 1]}}
            await ws.send(json.dumps(message))
        elif op == 11:
            self.acknowledged = True
        elif op == 1:
            await ws.send(json.dumps({'op': 1, 'd': self.sequence}))
        elif op == 7:
            raise ConnectionError('网关要求重连')
        elif op == 9:
            self.session_id, self.sequence = None, None
            self.qq.expires_at = 0
            raise ConnectionError('网关会话已失效')
        elif op == 0:
            if event.get('t') == 'READY':
                self.session_id = event['d']['session_id']
                log.info('QQ 网关鉴权成功')
                self.on_status('online', '')
            else:
                # enqueue commits before advancing sequence, including on redelivery.
                self.bot.enqueue(event)
                if event.get('t') == 'RESUMED':
                    self.on_status('online', '')
            if isinstance(event.get('s'), int):
                self.sequence = event['s']

    async def heartbeat(self, ws, interval):
        try:
            while True:
                await asyncio.sleep(interval)
                if not self.acknowledged:
                    await ws.close(code=4000, reason='heartbeat timeout')
                    return
                self.acknowledged = False
                await ws.send(json.dumps({'op': 1, 'd': self.sequence}))
        except asyncio.CancelledError:
            raise
        except Exception:
            await ws.close()

    async def session(self, ws):
        heartbeat = None
        try:
            first = json.loads(await asyncio.wait_for(ws.recv(), HELLO_TIMEOUT))
            if first.get('op') != 10:
                raise ConnectionError('网关首个消息不是 Hello')
            await self.dispatch(ws, first)
            heartbeat = asyncio.create_task(self.heartbeat(ws, self.interval))
            async for raw in ws:
                event = json.loads(raw)
                await self.dispatch(ws, event)
                if event.get('op') == 10:
                    if heartbeat:
                        heartbeat.cancel()
                        with suppress(asyncio.CancelledError):
                            await heartbeat
                    heartbeat = asyncio.create_task(self.heartbeat(ws, self.interval))
        finally:
            if heartbeat:
                heartbeat.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat
            await ws.close()

    async def run(self):
        delay = 1
        while True:
            started = time.monotonic()
            try:
                self.on_status('connecting', '')
                url = await self.qq.gateway()
                async with websockets.connect(url, open_timeout=15, ping_interval=None, max_size=131072, max_queue=16) as ws:
                    await self.session(ws)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('QQ 连接中断 (%s)，即将重试', type(exc).__name__)
                self.on_status('reconnecting', str(exc) if isinstance(exc, QQError) else type(exc).__name__)
            else:
                self.on_status('reconnecting', '连接已关闭，准备重连')
            if time.monotonic() - started > 60:
                delay = 1
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 60)
