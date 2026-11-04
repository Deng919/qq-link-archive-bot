"""Public archive API, independent of the transport or running event loop."""
from dataclasses import dataclass

from .storage import Store
from .urls import extract_urls, normalize_url, note_without_urls


@dataclass(frozen=True)
class IngestResult:
    items: list[dict]
    duplicate: bool


class ArchiveService:
    def __init__(self, store: Store, *, fetcher=None, ai=None):
        self.store = store
        self.fetcher = fetcher
        self.ai = ai

    def ingest(self, owner: str, message_id: str, text: str) -> IngestResult:
        if not owner or not message_id or len(text) > 12000:
            raise ValueError('发送者、消息标识不能为空，消息不能超过 12000 字符')
        raw = extract_urls(text)
        if not raw:
            raise ValueError('请直接发送 HTTP(S) 原网址，卡片中没有可读取的链接')
        if len(raw) > 5:
            raise ValueError('每条消息最多支持 5 个链接，请分开发送')
        pairs = [(url, normalize_url(url)) for url in raw]
        items, duplicate = self.store.save(owner, message_id, note_without_urls(text), pairs)
        return IngestResult(items, duplicate)
