"""HTTP boundary for the local, version-specific WeChat adapter."""
from typing import Any, Protocol
from urllib.parse import urlsplit
import asyncio
import json
import re
import httpx

from .channels import ChannelError


class WeChatProvider(Protocol):
    async def poll(self, after: int) -> tuple[list[dict[str, Any]], int]: ...
    async def send_text(self, target: str, content: str, *, reply_to: str, msg_seq: int, request_id: str) -> dict[str, Any]: ...
    async def send_file(self, target, path, info, *, reply_to: str, msg_seq: int, request_id: str) -> dict[str, Any]: ...
    def status(self) -> dict[str, Any]: ...
    async def close(self) -> None: ...


class HttpWeChatProvider:
    # In-process native providers have no remote stream to validate.
    requires_stream_binding = True

    def __init__(self, url: str, key: str, *, client=None):
        parsed = urlsplit(url)
        if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost')
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in ('', '/')):
            raise ValueError('微信适配器地址必须是本机HTTP地址，不能包含凭据或查询参数')
        if not isinstance(key, str) or not 24 <= len(key) <= 256 or any(not 33 <= ord(c) <= 126 for c in key):
            raise ValueError('微信适配器密钥必须是24至256个可见ASCII字符')
        self.url, self.key = url.rstrip('/'), key
        self.client = client or httpx.AsyncClient(base_url=self.url+'/',
            headers={'Authorization': 'Bearer '+key}, trust_env=False, follow_redirects=False, timeout=30)
        self._status = {'enabled': True, 'online': False}
        self.stream_id = None
        self.ready = False

    async def _json(self, method, path, **kwargs):
        try:
            async with self.client.stream(method, path, timeout=90, **kwargs) as response:
                content = bytearray()
                async for block in response.aiter_bytes(chunk_size=65536):
                    if len(content) + len(block) > 4*1024*1024: raise ValueError()
                    content.extend(block)
                data = json.loads(content)
        except (httpx.HTTPError, ValueError, TypeError):
            raise ChannelError('adapter_unavailable', uncertain=method == 'POST') from None
        if response.status_code >= 400:
            raise ChannelError('adapter_http_'+str(response.status_code), uncertain=method=='POST' and response.status_code>=500)
        if not isinstance(data, dict):
            raise ChannelError('invalid_adapter_response', uncertain=method == 'POST')
        return data

    async def poll(self, after):
        status = await self._json('GET', '/v1/status')
        stream = status.get('stream_id')
        if not isinstance(stream, str) or not stream:
            raise ChannelError('invalid_adapter_status')
        if self.stream_id and self.stream_id != stream:
            raise ChannelError('channel_stream_changed')
        data = await self._json('GET', '/v1/events', params={'after': after, 'limit': 100, 'wait': 25})
        events, cursor = data.get('events'), data.get('next_cursor')
        if not isinstance(events, list) or type(cursor) is not int or cursor < after:
            raise ChannelError('invalid_adapter_events')
        previous = after
        for event in events:
            if (not isinstance(event, dict) or event.get('platform') != 'wechat'
                    or type(event.get('event_id')) is not int or event['event_id']<=previous):
                raise ChannelError('invalid_adapter_event')
            previous = event['event_id']
        if cursor != previous: raise ChannelError('invalid_adapter_events')
        self.stream_id = stream
        self.ready = status.get('online') is True
        self._status = {'enabled': True, 'online': status.get('online', False)}
        return events, cursor

    async def _send(self, body, request_id):
        if not self.stream_id: raise ChannelError('adapter_not_ready')
        data = await self._json('POST', '/v1/messages', headers={
            'Idempotency-Key': request_id}, json=dict(body,stream_id=self.stream_id))
        deadline = asyncio.get_running_loop().time()+90
        rid = data.get('request_id')
        if not isinstance(rid,str) or not re.fullmatch('[0-9a-f]{32}',rid):
            raise ChannelError('invalid_send_receipt', uncertain=True)
        while data.get('state') in ('queued','sending'):
            if asyncio.get_running_loop().time()>=deadline:
                raise ChannelError('send_unconfirmed',uncertain=True)
            await asyncio.sleep(.2)
            try: data = await self._json('GET','/v1/messages/'+rid)
            except ChannelError: raise ChannelError('send_unconfirmed',uncertain=True) from None
        state=data.get('state')
        if state == 'unknown':
            raise ChannelError('send_unknown', uncertain=True)
        if state != 'sent':
            raise ChannelError('send_rejected')
        return data

    async def send_text(self, target, content, *, reply_to, msg_seq, request_id):
        return await self._send({'type':'text','mode':'proactive','platform':'wechat',
                                 'target':target,'content':content},request_id)

    async def send_file(self, target, path, info, *, reply_to, msg_seq, request_id):
        with path.open('rb') as source:
            uploaded = await self._json('POST','/v1/files',files={
                'file':(info['filename'],source,info['content_type'])})
        fid=uploaded.get('file_id')
        if not isinstance(fid,str) or uploaded.get('state')!='ready':
            raise ChannelError('invalid_file_receipt')
        return await self._send({'type':'file','mode':'proactive','platform':'wechat',
                                 'target':target,'file_id':fid},request_id)

    def status(self):
        return dict(self._status)

    async def close(self):
        await self.client.aclose()
