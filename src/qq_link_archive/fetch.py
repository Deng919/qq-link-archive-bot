"""Public-page downloader: pin validated DNS results and verify TLS hostnames."""
from dataclasses import dataclass
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup

MAX_BYTES = 1024 * 1024


class FetchError(ValueError):
    pass


@dataclass(frozen=True)
class Page:
    title: str
    text: str
    final_url: str


@dataclass(frozen=True)
class RawPage:
    status: int
    headers: dict
    body: bytes


def resolve_public(url: str) -> str:
    try:
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or not p.hostname or p.username is not None or p.password is not None:
            raise FetchError('仅抓取不含登录凭据的公开 HTTP(S) 页面')
        port = p.port or (443 if p.scheme == 'https' else 80)
        if port not in (80, 443) or '%' in p.hostname or any(ord(c) < 33 for c in url):
            raise FetchError('不允许的端口或网址')
        answers = socket.getaddrinfo(p.hostname, port, type=socket.SOCK_STREAM)
        addresses = [answer[4][0] for answer in answers]
        if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise FetchError('不抓取内网、回环或保留地址')
        return addresses[0]
    except (OSError, ValueError) as exc:
        if isinstance(exc, FetchError):
            raise
        raise FetchError('无法安全解析目标地址') from None


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout)
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), self.timeout)


class _PinnedHTTPS(_PinnedHTTP):
    def connect(self):
        super().connect()
        try:
            self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=self.host)
        except BaseException:
            self.close()
            raise


def _request(url, address, deadline):
    p = urlsplit(url)
    host = p.hostname.encode('idna').decode('ascii')
    timeout = min(8, max(0.1, deadline - time.monotonic()))
    conn_type = _PinnedHTTPS if p.scheme == 'https' else _PinnedHTTP
    conn = conn_type(host, p.port or (443 if p.scheme == 'https' else 80), address, timeout)
    path = quote(p.path or '/', safe='/%:@!$&\'()*+,;=-._~')
    if p.query:
        path += '?' + quote(p.query, safe='/%?:@!$&\'()*+,;=-._~[]')
    try:
        conn.request('GET', path, headers={'User-Agent': 'QQLinkArchive/0.1', 'Accept-Encoding': 'identity', 'Accept': 'text/html,text/plain'})
        response = conn.getresponse()
        headers = {k.lower(): v for k, v in response.getheaders()}
        if response.status in (301, 302, 303, 307, 308):
            return RawPage(response.status, headers, b'')
        if int(headers.get('content-length', '0')) > MAX_BYTES:
            raise FetchError('页面超过 1 MiB 限制')
        if headers.get('content-encoding', 'identity').lower() != 'identity':
            raise FetchError('不接收压缩或流式媒体内容')
        body = bytearray()
        while len(body) <= MAX_BYTES:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError('页面读取超时')
            if conn.sock:
                conn.sock.settimeout(min(8, remaining))
            chunk = response.read1(min(16384, MAX_BYTES + 1 - len(body)))
            if not chunk:
                break
            body.extend(chunk)
        return RawPage(response.status, headers, bytes(body))
    finally:
        conn.close()


def fetch_page(url: str) -> Page:
    deadline = time.monotonic() + 15
    for hop in range(4):
        address = resolve_public(url)
        if time.monotonic() >= deadline:
            raise FetchError('页面访问超时')
        raw = _request(url, address, deadline)
        if raw.status in (301, 302, 303, 307, 308):
            target = raw.headers.get('location')
            if not target or hop == 3:
                raise FetchError('页面重定向过多或没有目标')
            url = urljoin(url, target)
            continue
        if raw.status != 200:
            raise FetchError(f'页面 HTTP 状态 {raw.status}')
        if len(raw.body) > MAX_BYTES:
            raise FetchError('页面超过 1 MiB 限制')
        content_type = raw.headers.get('content-type', '').split(';')[0].strip().lower()
        if content_type not in ('text/html', 'application/xhtml+xml', 'text/plain'):
            raise FetchError('不是支持的公开文本页面')
        if content_type == 'text/plain':
            return Page('', raw.body.decode('utf-8', errors='replace')[:16000], url)
        soup = BeautifulSoup(raw.body, 'html.parser')
        title = soup.title.get_text(' ', strip=True)[:200] if soup.title else ''
        for node in soup(['script', 'style', 'noscript', 'nav', 'footer', 'iframe']):
            node.decompose()
        return Page(title, soup.get_text(' ', strip=True)[:16000], url)
    raise FetchError('页面跳转失败')
