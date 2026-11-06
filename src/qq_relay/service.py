"""QQ transport coordination; business decisions belong to API callers."""
import asyncio
from datetime import datetime
import hmac
import secrets
import time
from .files import Files
from .qq import QQError
from .store import Store, RelayError


class Relay:
    def __init__(self, settings, qq):
        self.settings, self.qq = settings, qq
        self.store = Store(settings.db_path, event_bytes=settings.event_bytes,
            file_quota=settings.file_quota, retention_days=settings.retention_days, file_limit=settings.file_limit)
        self.store.check_account(settings.app_id)
        self.store.set_configured_allowed(settings.allowed)
        self.files = Files(self.store, settings)
        self.changed = asyncio.Event()
        self.qq_state = 'disconnected'
        self.pair_code = ''
        self.pair_until = 0

    def enable_pairing(self):
        self.pair_code = secrets.token_urlsafe(18)
        self.pair_until = time.monotonic() + 600

    def checkpoint(self): return self.store.checkpoint()
    def ready(self, sid, seq): self.store.ready(sid, seq)
    def reset_checkpoint(self): self.store.reset_checkpoint()

    def enqueue(self, event, sid, seq):
        d = event.get('d', {})
        owner = (d.get('author') or {}).get('user_openid')
        if not isinstance(owner, str) or not owner or not isinstance(d.get('id'), str):
            raise RelayError('invalid_qq_event')
        content = d.get('content', '')
        if isinstance(content, str) and content.startswith('/relay-bind '):
            code = content[len('/relay-bind '):].strip()
            if self.pair_code and time.monotonic() < self.pair_until and hmac.compare_digest(code.encode(), self.pair_code.encode()):
                self.store.allow(owner)
                self.pair_code = ''
            self.ready(sid, seq)  # binding control secrets are never persisted
            return
        if not self.store.is_allowed(owner):
            self.ready(sid, seq)
            return
        if self.store.ingest(self.settings.app_id, event, sid, seq) is not None:
            self.changed.set()

    def send(self, body, key):
        if not isinstance(key, str) or not 1 <= len(key) <= 128:
            raise RelayError('idempotency_key_required')
        if not isinstance(body, dict): raise RelayError('invalid_message')
        if 'stream_id' in body and body['stream_id'] != self.store.status()['stream_id']:
            raise RelayError('relay_stream_changed',409)
        old = self.store.message_by_key(key, body)
        if old: return old
        kind = body.get('type')
        if kind not in ('text', 'file'): raise RelayError('unsupported_message_type')
        if kind == 'text' and (not isinstance(body.get('content'), str) or not body['content'] or len(body['content'].encode()) > 16000):
            raise RelayError('invalid_content')
        if kind == 'file': self.files.ready_path(body.get('file_id'))
        mode = body.get('mode', 'reply')
        expires, reply_id = 0, ''
        if mode == 'reply':
            if type(body.get('reply_to')) is not int or body['reply_to'] < 1:
                raise RelayError('reply_context_required')
            if 'target' in body: raise RelayError('reply_target_derived')
            context = self.store.event(body['reply_to'])
            target, reply_id = context['sender'], context['message_id']
            received = context['received_at']
            stamp = context.get('timestamp')
            if isinstance(stamp, str):
                try: received = min(received, datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp())
                except (ValueError, OverflowError): pass
            expires = received + self.settings.reply_seconds
            if time.time() >= expires: raise RelayError('reply_expired', 409)
        elif mode == 'proactive':
            if 'reply_to' in body: raise RelayError('ambiguous_target')
            target = body.get('target')
        else: raise RelayError('unsupported_mode')
        if not isinstance(target, str) or not self.store.is_allowed(target):
            raise RelayError('target_not_allowed', 403)
        return self.store.enqueue_message(key, body, target, reply_id, expires)

    async def sender(self):
        while True:
            row = self.store.claim_message()
            if not row:
                await asyncio.sleep(.05)
                continue
            rid, body = row['request_id'], row['body']
            sending = False
            try:
                if not self.store.is_allowed(row['target']): raise RelayError('target_not_allowed', 403)
                if row['expires'] and time.time() >= row['expires']: raise RelayError('reply_expired', 409)
                payload = {'msg_type': 0 if body['type'] == 'text' else 7}
                if row['reply_id']: payload.update(msg_id=row['reply_id'], msg_seq=row['msg_seq'])
                if body['type'] == 'text': payload['content'] = body['content']
                else:
                    path, info = self.files.ready_path(body['file_id'])
                    media = await self.qq.upload(row['target'], path, info['filename'], info['content_type'])
                    payload['media'] = {'file_info': media['file_info']}
                if row['expires'] and time.time() >= row['expires']: raise RelayError('reply_expired', 409)
                sending = True
                result = await self.qq.send(row['target'], payload)
                self.store.finish_message(rid, 'sent', result)
            except asyncio.CancelledError:
                self.store.finish_message(rid, 'unknown' if sending else 'failed', error='interrupted_send')
                raise
            except QQError as exc:
                uncertain = exc.uncertain or exc.status in (0, 200) or exc.status >= 500
                self.store.finish_message(rid, 'unknown' if sending and uncertain else 'failed', error=f'qq_{exc.status}_{exc.code}')
            except RelayError as exc:
                self.store.finish_message(rid, 'failed', error=exc.code)
            except Exception as exc:
                self.store.finish_message(rid, 'unknown' if sending else 'failed', error=type(exc).__name__)

    async def file_worker(self):
        while True:
            rows = self.store.pending_files()
            if rows: await asyncio.to_thread(self.files.fetch, rows[0])
            else: await asyncio.sleep(.2)

    async def maintenance(self):
        while True:
            await asyncio.to_thread(self.files.cleanup)
            await asyncio.sleep(60)

    def status(self):
        return dict(self.store.status(), qq=self.qq_state, scenes=['c2c'],
            capabilities=['text', 'file', 'raw_events'], file_limit=self.settings.file_limit,
            file_quota=self.settings.file_quota, reply_seconds=self.settings.reply_seconds)
