"""Explicit environment configuration. Secret fields never appear in repr."""
from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    db_path: Path
    app_id: str = ''
    app_secret: str = field(default='', repr=False)
    allowed: tuple[str, ...] = ()
    ai_base_url: str = ''
    ai_model: str = ''
    ai_key: str = field(default='', repr=False)

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        base = env.get('QQ_ARCHIVE_AI_BASE_URL', '').rstrip('/')
        model = env.get('QQ_ARCHIVE_AI_MODEL', '')
        key = env.get('QQ_ARCHIVE_AI_KEY', '')
        if (base or model or key) and not (base and model):
            raise ValueError('启用 AI 需要同时配置 QQ_ARCHIVE_AI_BASE_URL 和 QQ_ARCHIVE_AI_MODEL')
        if base:
            p = urlsplit(base)
            if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.query or p.fragment:
                raise ValueError('QQ_ARCHIVE_AI_BASE_URL 必须是无凭据、无查询参数的 HTTP(S) 地址')
        return cls(Path(env.get('QQ_ARCHIVE_DB', 'data/archive.sqlite')).expanduser().resolve(), env.get('QQ_BOT_APP_ID', ''), env.get('QQ_BOT_APP_SECRET', ''), tuple(v.strip() for v in env.get('QQ_ARCHIVE_ALLOWED_OPENIDS', '').split(',') if v.strip()), base, model, key)

    def require_qq(self):
        missing = [name for name, value in [('QQ_BOT_APP_ID', self.app_id), ('QQ_BOT_APP_SECRET', self.app_secret)] if not value]
        if missing:
            raise ValueError('请配置：' + '、'.join(missing))
