"""Conservative URL extraction: never reorder or remove query parameters."""
import re
from urllib.parse import urlsplit, urlunsplit

URL_RE = re.compile(r'https?://[^\s<>"\u201c\u201d\u300c\u300d，。；！？、]+', re.I)


def extract_urls(text: str) -> list[str]:
    urls = []
    for match in URL_RE.finditer(text):
        value = match.group()
        for left, right in [('(', ')'), ('[', ']'), ('（', '）')]:
            while match.start() > 0 and text[match.start() - 1] == left and value.endswith(right) and value.count(right) > value.count(left):
                value = value[:-1]
        if value:
            urls.append(value)
    return urls


def normalize_url(url: str) -> str:
    if len(url) > 4096 or any(ord(c) < 32 for c in url):
        raise ValueError('网址过长或包含控制字符')
    p = urlsplit(url)
    if p.scheme.lower() not in ('http', 'https') or not p.hostname:
        raise ValueError('仅支持完整的 HTTP(S) 网址')
    host = p.hostname.encode('idna').decode('ascii').lower()
    host = f'[{host}]' if ':' in host else host
    port = p.port
    netloc = host
    if port and (p.scheme.lower(), port) not in [('http', 80), ('https', 443)]:
        netloc += f':{port}'
    # Keep userinfo verbatim as archived text; the downloader rejects it.
    if '@' in p.netloc:
        netloc = p.netloc.rsplit('@', 1)[0] + '@' + netloc
    return urlunsplit((p.scheme.lower(), netloc, p.path or '/', p.query, p.fragment))


def note_without_urls(text: str) -> str:
    return URL_RE.sub('', text).strip(' \n\t，。；:：()（）')[:12000]
