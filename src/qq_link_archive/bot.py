"""QQ message policy and durable work processing, independent of WebSocket I/O."""
import asyncio
from datetime import datetime, timezone
import hmac
import logging
import re
import secrets
import time

from .urls import URL_RE

log = logging.getLogger(__name__)
HELP = '直接发送网址和备注即可收藏（每条最多5个链接）。\n命令：最近、搜索 关键词、查看 编号、帮助。\n链接先保存，页面摘要在后台整理。'


def safe_text(text: str, limit=1500) -> str:
    text = URL_RE.sub('[链接]', text)
    text = re.sub(r'(?i)(?:[a-z0-9_-]+\.)+[a-z]{2,}(?::\d+)?(?:/[^\s]*)?', '[链接]', text)
    return ''.join(c for c in text if c.isprintable() or c == '\n').replace('.', '·')[:limit]


class Pairing:
    def __init__(self, code: str | None = None, ttl=600):
        self.code = code or secrets.token_urlsafe(18)
        self.expires_at = time.monotonic() + ttl
        self.used = False

    def consume(self, code: str) -> bool:
        if self.used or time.monotonic() > self.expires_at or not hmac.compare_digest(code.encode(), self.code.encode()):
            return False
        self.used = True
        return True


class Bot:
    def __init__(self, service, qq, *, allowed=(), pairing=None):
        self.service = service
        self.store = service.store
        self.qq = qq
        self.allowed = set(allowed)
        self.pairing = pairing
        self.store.recover_inbox()

    def enqueue(self, payload: dict) -> bool:
        if payload.get('t') != 'C2C_MESSAGE_CREATE':
            return False
        d = payload.get('d')
        if not isinstance(d, dict) or not isinstance(d.get('author'), dict):
            return False
        owner, mid, content = d['author'].get('user_openid'), d.get('id'), d.get('content', '')
        if not all(isinstance(v, str) and v for v in (owner, mid)) or not isinstance(content, str):
            return False
        if len(owner) > 256 or len(mid) > 512:
            return False
        content = content.strip()
        authorized = owner in self.allowed or self.store.is_allowed(owner)
        if content.startswith('绑定 '):
            if len(content) > 256 or not content.startswith('绑定 ') or not self.pairing or not self.pairing.consume(content[3:].strip()):
                return False
            self.store.allow(owner)
            content = '__paired__'  # never persist the pairing secret
        elif not authorized:
            return False
        if not content:
            content = '__missing_url__'
        if len(content) > 12000:
            content = '__too_long__'
        received_at = time.time()
        try:
            timestamp = datetime.fromisoformat(d['timestamp'].replace('Z', '+00:00'))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            received_at = min(received_at, timestamp.timestamp())
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            pass
        return self.store.enqueue(owner, mid, content, received_at)

    def _answer(self, row) -> str:
        owner, content = row['owner'], row['content']
        if content == '__paired__':
            return '绑定成功。' + HELP
        if content in ('帮助', '/help', 'help'):
            return HELP
        if content == '__too_long__':
            return '消息超过12000字符，请分开发送。'
        if content == '最近':
            items = self.store.list(owner, 10)
        elif content.startswith('搜索 '):
            items = self.store.search(owner, content[3:].strip(), 10)
        elif content.startswith('查看 '):
            try:
                item = self.store.get(owner, int(content[3:].strip()))
            except ValueError:
                return '请发送“查看 编号”，例如：查看 1。'
            if not item:
                return '没有找到这条归档。'
            status = {'pending': '等待整理', 'complete': '整理完成', 'failed': item['error']}.get(item['status'], item['status'])
            return f'#{item["id"]} {item["title"] or "未命名链接"}\n分类：{ "、".join(item["tags"]) or "未分类"}\n状态：{status}\n摘要：{item["summary"] or "暂无，可稍后再查询"}\n备注：{"；".join(item["notes"])[:300]}'
        else:
            try:
                result = self.service.ingest(owner, row['msg_id'], content)
                prefix = '已保存（重复投递已去重）' if result.duplicate else '已保存'
                lines = [f'#{i["id"]} {i["title"] or "未命名链接"}' for i in result.items]
                return prefix + '\n' + '\n'.join(lines) + '\n新链接正在后台整理；发送“查看 编号”查询。'
            except ValueError as exc:
                return str(exc)
        return '\n'.join(f'#{i["id"]} {i["title"] or "未命名链接"}' for i in items) or '没有找到归档。'

    async def process_one(self) -> bool:
        row = self.store.claim_inbox()
        if row is None:
            return False
        try:
            reply = row['reply'] or safe_text(self._answer(row))
            if not row['reply']:
                self.store.prepare_reply(row['id'], reply)
            # Current docs disagree between 5 and 60 minutes: stay inside 4 min.
            if time.time() - row['received_at'] >= 240:
                self.store.finish_inbox(row['id'], 'done', 'expired')
                return True
            await self.qq.reply(row['owner'], reply, row['msg_id'], 1)
            self.store.finish_inbox(row['id'], 'done', 'sent')
        except Exception as exc:
            self.store.finish_inbox(row['id'], 'failed', 'failed')
            log.warning('消息处理失败 (%s)；已保存的链接仍在数据库中', type(exc).__name__)
        return True

    async def worker(self):
        while True:
            if not await self.process_one():
                await asyncio.sleep(0.25)

    async def enrich_worker(self):
        while True:
            count = await asyncio.to_thread(self.service.enrich_pending, None, 1)
            if not count:
                await asyncio.sleep(1)
