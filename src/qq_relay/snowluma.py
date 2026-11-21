"""Local SnowLuma OneBot boundary; no AI or archive decisions."""
from datetime import datetime, timezone
import json
import time
from urllib.parse import urlsplit

import httpx

from .channels import ChannelError


def validate_connection(url, key, *, require_key=True):
    p = urlsplit(url)
    if (p.scheme != 'http' or p.hostname not in ('127.0.0.1', 'localhost')
            or p.username or p.password or p.path not in ('', '/') or p.query or p.fragment):
        raise ValueError('SnowLuma必须使用本机HTTP地址')
    if not isinstance(key, str) or ((require_key or key) and
            (not 1 <= len(key) <= 256 or any(not 33 <= ord(c) <= 126 for c in key))):
        raise ValueError('SnowLuma密钥必须是1至256个可见ASCII字符')


def normalize(raw, account, allowed):
    if (not isinstance(raw, dict) or raw.get('post_type') != 'message'
            or raw.get('message_type') != 'private' or raw.get('sub_type') not in (None, 'friend')
            or str(raw.get('self_id')) != account or str(raw.get('user_id')) == account
            or str(raw.get('user_id')) not in allowed):
        return None
    if type(raw.get('message_id')) is not int or type(raw.get('time')) is not int:
        raise ChannelError('invalid_onebot_event')
    segments = raw.get('message')
    if not isinstance(segments, list): raise ChannelError('invalid_onebot_segments')
    text, attachments = [], []
    for segment in segments:
        if not isinstance(segment, dict) or not isinstance(segment.get('data'), dict):
            raise ChannelError('invalid_onebot_segment')
        kind, data = segment.get('type'), segment['data']
        if kind == 'text':
            if not isinstance(data.get('text'), str): raise ChannelError('invalid_onebot_text')
            text.append(data['text'])
        elif kind not in ('reply', 'at'):
            name = str(data.get('name') or data.get('file') or kind)
            if any(c in name for c in ('/', '\\', '?', '#')): name = str(kind)
            item = {'content_type': {'image':'image/unknown','record':'audio/unknown',
                    'video':'video/unknown','json':'application/json','xml':'application/xml'}.get(kind,'application/octet-stream'),
                    'filename': name[:256]}
            size = data.get('file_size', data.get('size'))
            if isinstance(size, (int, str)) and str(size).isdigit(): item['size'] = int(size)
            attachments.append(item)
    try: stamp = datetime.fromtimestamp(raw['time'], timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError): raise ChannelError('invalid_onebot_time') from None
    return dict(platform='qq_personal', account=account, scene='c2c', sender=str(raw['user_id']),
                message_id=str(raw['message_id']), timestamp=stamp, received_at=time.time(),
                content=''.join(text), attachments=attachments, raw=raw)


class SnowLumaProvider:
    requires_stream_binding = True

    def __init__(self, settings, *, client=None):
        validate_connection(settings.personal_qq_url, settings.personal_qq_key)
        self.account = settings.personal_qq_account
        self.allowed = settings.personal_qq_allowed
        self.stream_id = 'onebot:' + self.account
        self.ready = False
        self.client = client or httpx.AsyncClient(base_url=settings.personal_qq_url.rstrip('/')+'/',
            headers={'Authorization':'Bearer '+settings.personal_qq_key}, trust_env=False,
            follow_redirects=False, timeout=90)

    async def _call(self, action, body, *, sending=False):
        try:
            async with self.client.stream('POST', '/'+action, json=body) as response:
                content = bytearray()
                async for block in response.aiter_bytes(chunk_size=65536):
                    if len(content)+len(block)>4*1024*1024: raise ValueError()
                    content.extend(block)
                data = json.loads(content)
            if response.status_code != 200 or not isinstance(data, dict): raise ValueError()
            if data.get('status') != 'ok' or data.get('retcode') != 0 or not isinstance(data.get('data'), dict):
                raise ValueError()
            return data['data']
        except (httpx.HTTPError, ValueError, TypeError):
            self.ready = False
            raise ChannelError('onebot_send_unconfirmed' if sending else 'onebot_unavailable', uncertain=sending) from None

    async def _verify(self):
        self.ready = False
        data = await self._call('get_login_info', {})
        if str(data.get('user_id')) != self.account: raise ChannelError('onebot_account_changed')

    async def poll(self, after):
        started = int(time.time())
        await self._verify()
        status = await self._call('get_status', {})
        if status.get('online') is not True: raise ChannelError('onebot_offline')
        if not after:
            self.ready = True
            return [], int(time.time())
        events, cursor = [], after
        for peer in self.allowed:
            data = await self._call('get_friend_msg_history', {'user_id':int(peer), 'count':100})
            history = data.get('messages')
            if not isinstance(history, list) or any(not isinstance(e, dict) or type(e.get('time')) is not int for e in history):
                raise ChannelError('invalid_onebot_history')
            if len(history) >= 100 and min(e['time'] for e in history) > after-2:
                raise ChannelError('onebot_history_gap')
            for raw in history:
                if raw['time'] < after-2: continue
                # History API deliberately strips post_type/self_id. Its source
                # is the verified HTTP account, never inferred from the peer.
                restored = dict(raw)
                restored.setdefault('self_id', self.account)
                restored.setdefault('post_type', 'message_sent' if str(raw.get('user_id')) == self.account else 'message')
                event = normalize(restored, self.account, (peer,))
                if event:
                    events.append(event)
                    cursor = max(cursor, raw['time'])
        await self._verify()
        self.ready = True
        # Later contacts may contain messages that arrived after an earlier
        # contact was read. Never advance the shared watermark past poll start.
        return sorted(events, key=lambda e:(e['timestamp'],e['message_id'])), max(after, min(cursor, started))

    async def _send(self, target, message):
        if target not in self.allowed: raise ChannelError('target_not_allowed')
        await self._verify()
        result = await self._call('send_private_msg', {'user_id':int(target),'message':message}, sending=True)
        if type(result.get('message_id')) is not int or result['message_id'] == 0:
            raise ChannelError('onebot_send_unconfirmed', uncertain=True)
        self.ready = True
        return result

    async def send_text(self, target, content, *, reply_to, msg_seq, request_id):
        return await self._send(target, [{'type':'text','data':{'text':content}}])

    async def send_file(self, target, path, info, *, reply_to, msg_seq, request_id):
        kind = 'image' if info['content_type'].startswith('image/') else 'file'
        return await self._send(target, [{'type':kind,'data':{'file':path.resolve().as_uri(),
            'name':info['filename']}}])

    def status(self): return {'enabled':True,'online':self.ready}

    async def close(self): await self.client.aclose()
