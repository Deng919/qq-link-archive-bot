from dataclasses import dataclass, field
from pathlib import Path
import secrets


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    app_id: str = ''
    app_secret: str = field(default='', repr=False)
    api_key: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    port: int = 17860
    allowed: tuple[str, ...] = ()
    file_limit: int = 200 * 1024 * 1024
    file_quota: int = 1024 * 1024 * 1024
    retention_days: int = 7
    event_bytes: int = 128 * 1024 * 1024
    reply_seconds: int = 240
    wechat_url: str = ''
    wechat_key: str = field(default='', repr=False)
    wechat_allowed: tuple[str, ...] = ()
    personal_qq_url: str = ''
    personal_qq_key: str = field(default='', repr=False)
    personal_qq_account: str = ''
    personal_qq_allowed: tuple[str, ...] = ()

    @property
    def db_path(self):
        return self.data_dir / 'relay.sqlite'

    def validate(self, qq=True, *, require_wechat_key=True):
        if qq and (not self.app_id or not self.app_secret):
            raise ValueError('请填写 QQ AppID 和 AppSecret')
        if not isinstance(self.api_key, str) or not 24 <= len(self.api_key) <= 256 or any(not 33 <= ord(c) <= 126 for c in self.api_key):
            raise ValueError('本机 API 密钥需为24至256个可见ASCII字符，不能包含空格或换行')
        if not 0 <= self.port <= 65535:
            raise ValueError('API 端口应在0至65535之间')
        if not 1 <= self.retention_days <= 365 or not 1 <= self.reply_seconds <= 3600:
            raise ValueError('请检查保留天数和回复有效期')
        if (require_wechat_key or self.wechat_key) and bool(self.wechat_url) != bool(self.wechat_key):
            raise ValueError('微信适配器地址和密钥必须同时填写')
        if self.wechat_url:
            from urllib.parse import urlsplit
            parsed = urlsplit(self.wechat_url)
            if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost')
                    or parsed.username or parsed.password or parsed.query or parsed.fragment
                    or parsed.path not in ('', '/')):
                raise ValueError('微信适配器必须使用本机HTTP地址')
            if self.wechat_key and (not 24 <= len(self.wechat_key) <= 256 or any(not 33 <= ord(c) <= 126 for c in self.wechat_key)):
                raise ValueError('微信适配器密钥需为24至256个可见ASCII字符')
        if not 1 <= self.file_limit <= 200 * 1024 * 1024 or self.file_quota < self.file_limit or self.event_bytes < 1024:
            raise ValueError('请检查文件大小、缓存配额及事件容量')
        if self.personal_qq_url:
            from .snowluma import validate_connection
            validate_connection(self.personal_qq_url, self.personal_qq_key, require_key=require_wechat_key)
            if (not self.personal_qq_account.isascii() or not self.personal_qq_account.isdigit()
                    or not self.personal_qq_allowed or any(not isinstance(p, str) or not p.isascii()
                    or not p.isdigit() or int(p) < 1 for p in self.personal_qq_allowed)):
                raise ValueError('QQ小号需配置账号及允许的私聊联系人')
