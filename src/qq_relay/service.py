"""QQ transport coordination; business decisions belong to API callers."""
import asyncio
from datetime import datetime
import hmac
import secrets
import sqlite3
import time
from .files import Files
from .qq import QQError
from .channels import ChannelError
from .store import Store, RelayError


class Relay:
    def __init__(self, settings, qq, *, wechat=None, personal_qq=None):
        self.settings, self.qq, self.wechat = settings, qq, wechat
        self.personal_qq = personal_qq
        self.store = Store(settings.db_path, event_bytes=settings.event_bytes,
            file_quota=settings.file_quota, retention_days=settings.retention_days, file_limit=settings.file_limit)
        self.store.check_account(settings.app_id)
        self.store.set_configured_allowed(settings.allowed)
        self.files = Files(self.store, settings)
        self.changed = asyncio.Event()
        self.qq_state = 'disconnected'
        self.pair_code = ''
        self.pair_until = 0
        self.wechat_error = ''
        self.personal_qq_error = ''

    def target_allowed(self, platform, target):
        if platform == 'qq_personal': return target in self.settings.personal_qq_allowed
        return target in self.settings.wechat_allowed if platform == 'wechat' else self.store.is_allowed(target)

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
        platform = 'qq'
        expires, reply_id = 0, ''
        if mode == 'reply':
            if type(body.get('reply_to')) is not int or body['reply_to'] < 1:
                raise RelayError('reply_context_required')
            if 'target' in body: raise RelayError('reply_target_derived')
            context = self.store.event(body['reply_to'])
            platform = context.get('platform', 'qq')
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
            platform = body.get('platform', 'qq')
        else: raise RelayError('unsupported_mode')
        if platform not in ('qq', 'wechat', 'qq_personal'):
            raise RelayError('unsupported_platform')
        if platform == 'wechat' and self.wechat is None:
            raise RelayError('wechat_unavailable', 503)
        if platform == 'qq_personal' and self.personal_qq is None:
            raise RelayError('personal_qq_unavailable', 503)
        if not isinstance(target, str) or not self.target_allowed(platform, target):
            raise RelayError('target_not_allowed', 403)
        return self.store.enqueue_message(key, body, target, reply_id, expires, platform=platform)

    def _claim_message(self, channel):
        if channel is None:
            for candidate in ('qq', 'wechat', 'qq_personal'):
                row = self._claim_message(candidate)
                if row: return row
            return None
        if channel == 'qq_personal':
            with self.store.connect() as db: stream = self.store._get(db, 'stream:qq_personal')
            if (self.personal_qq is None or not self.personal_qq.ready or self.personal_qq_error
                    or stream != self.personal_qq.stream_id): return None
        if channel in (None, 'wechat') and getattr(self.wechat, 'requires_stream_binding', False):
            with self.store.connect() as db:
                stream = self.store._get(db, 'stream:wechat')
            if (not self.wechat.ready or self.wechat_error or not stream
                    or stream != self.wechat.stream_id):
                if channel == 'wechat':
                    return None
                channel = 'qq'
        return self.store.claim_message(channel)

    async def sender(self, channel=None):
        while True:
            try:
                # SQLite's busy timeout must not block QQ, HTTP or shutdown.
                row = await asyncio.to_thread(self._claim_message, channel)
            except sqlite3.OperationalError as exc:
                if (getattr(exc, 'sqlite_errorcode', 0) & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                await asyncio.sleep(.05)
                continue
            if not row:
                await asyncio.sleep(.05)
                continue
            rid, body = row['request_id'], row['body']
            sending = False
            try:
                if not self.target_allowed(row['platform'], row['target']): raise RelayError('target_not_allowed', 403)
                if row['expires'] and time.time() >= row['expires']: raise RelayError('reply_expired', 409)
                platform = row.get('platform', 'qq')
                if platform in ('wechat', 'qq_personal'):
                    provider = self.wechat if platform == 'wechat' else self.personal_qq
                    if provider is None: raise RelayError(platform+'_unavailable', 503)
                    sending = True
                    if body['type'] == 'text':
                        result = await provider.send_text(row['target'], body['content'],
                            reply_to=row['reply_id'], msg_seq=row['msg_seq'], request_id=rid)
                    else:
                        path, info = self.files.ready_path(body['file_id'])
                        result = await provider.send_file(row['target'], path, info,
                            reply_to=row['reply_id'], msg_seq=row['msg_seq'], request_id=rid)
                    self.store.finish_message(rid, 'sent', result)
                    continue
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
            except ChannelError as exc:
                self.store.finish_message(rid, 'unknown' if sending and exc.uncertain else 'failed', error=row['platform']+'_'+exc.code)
            except RelayError as exc:
                self.store.finish_message(rid, 'failed', error=exc.code)
            except Exception as exc:
                self.store.finish_message(rid, 'unknown' if sending else 'failed', error=type(exc).__name__)

    async def file_worker(self):
        while True:
            rows = self.store.pending_files()
            if rows: await asyncio.to_thread(self.files.fetch, rows[0])
            else: await asyncio.sleep(.2)

    async def wechat_pump(self):
        if self.wechat is None:
            return
        cursor = self.store.channel_cursor('wechat')
        while True:
            try:
                events, next_cursor = await self.wechat.poll(cursor)
                accepted = [e for e in events if self.target_allowed('wechat', e.get('sender'))]
                self.store.ingest_channel_batch('wechat', self.wechat.stream_id, accepted, next_cursor)
                if accepted: self.changed.set()
                cursor = next_cursor
                self.wechat_error = ''
                if not events: await asyncio.sleep(.1)
            except (ChannelError, RelayError) as exc:
                self.wechat_error = exc.code
                await asyncio.sleep(2)
            except Exception:
                self.wechat_error = 'adapter_unavailable'
                await asyncio.sleep(2)

    async def maintenance(self):
        while True:
            await asyncio.to_thread(self.files.cleanup)
            await asyncio.sleep(60)

    async def personal_qq_pump(self):
        cursor = self.store.channel_cursor('qq_personal')
        while True:
            try:
                events, next_cursor = await self.personal_qq.poll(cursor)
                accepted = [e for e in events if self.target_allowed('qq_personal', e.get('sender'))]
                self.store.ingest_channel_batch('qq_personal', self.personal_qq.stream_id, accepted, next_cursor)
                if accepted: self.changed.set()
                cursor = next_cursor
                self.personal_qq_error = ''
            except (ChannelError, RelayError) as exc:
                self.personal_qq_error = exc.code
            except Exception:
                self.personal_qq_error = 'adapter_unavailable'
            await asyncio.sleep(2)

    def status(self):
        wechat = self.wechat.status() if self.wechat is not None else {'enabled': False, 'online': False}
        if self.wechat_error: wechat = dict(wechat, online=False, error=self.wechat_error)
        personal = self.personal_qq.status() if self.personal_qq is not None else {'enabled':False,'online':False}
        if self.personal_qq_error: personal = dict(personal, online=False, error=self.personal_qq_error)
        return dict(self.store.status(), qq=self.qq_state, wechat=wechat, qq_personal=personal,
            online=self.qq_state == 'online' or bool(wechat.get('online')) or bool(personal.get('online')), scenes=['c2c'],
            capabilities=['text', 'file', 'raw_events'], file_limit=self.settings.file_limit,
            file_quota=self.settings.file_quota, reply_seconds=self.settings.reply_seconds)
