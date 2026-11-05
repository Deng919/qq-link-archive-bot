import http.client
import ipaddress
import io
import socket
import time
from urllib.parse import quote, urljoin, urlsplit
import httpx

def resolve_public(url: str) -> str:
    try:
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or not p.hostname or p.username is not None or p.password is not None:
            raise ValueError('仅抓取不含登录凭据的公开 HTTP(S) 页面')
        port = p.port or (443 if p.scheme == 'https' else 80)
        if port not in (80, 443) or '%' in p.hostname or any(ord(c) < 33 for c in url):
            raise ValueError('不允许的端口或网址')
        answers = socket.getaddrinfo(p.hostname, port, type=socket.SOCK_STREAM)
        addresses = [answer[4][0] for answer in answers]
        if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise ValueError('不抓取内网、回环或保留地址')
        return addresses[0]
    except (OSError, ValueError) as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError('无法安全解析目标地址') from None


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
            if hasattr(self, 'deadline'):
                self.sock.settimeout(_remaining(self.deadline))
            # Use the same trusted CA bundle as the HTTPX API clients. Some
            # portable Windows Python runtimes have an incomplete system store.
            self.sock = httpx.create_ssl_context().wrap_socket(self.sock, server_hostname=self.host)
        except BaseException:
            self.close()
            raise


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('页面访问超过总时限')
    return min(8, remaining)


class _DeadlineReader(io.RawIOBase):
    def __init__(self, raw, sock, deadline):
        self.raw, self.sock, self.deadline = raw, sock, deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(_remaining(self.deadline))
        return self.raw.readinto(buffer)

    def close(self):
        try:
            self.raw.close()
        finally:
            super().close()


class _DeadlineSocket:
    def __init__(self, sock, deadline):
        self.sock, self.deadline = sock, deadline

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def sendall(self, data):
        self.sock.settimeout(_remaining(self.deadline))
        self.sock.sendall(data)

    def makefile(self, mode):
        # Use socket.makefile to retain its descriptor reference while HTTPResponse
        # owns the reader, including when HTTPConnection closes a Connection: close socket.
        raw = self.sock.makefile(mode, buffering=0)
        return io.BufferedReader(_DeadlineReader(raw, self.sock, self.deadline))


def _open(url, method, body, deadline):
    address = resolve_public(url)
    p = urlsplit(url)
    connection = (_PinnedHTTPS if p.scheme == 'https' else _PinnedHTTP)(
        p.hostname.encode('idna').decode('ascii'), p.port or (443 if p.scheme == 'https' else 80),
        address, _remaining(deadline))
    connection.deadline = deadline
    try:
        connection.connect()
        connection.sock = _DeadlineSocket(connection.sock, deadline)
        target = quote(p.path or '/', safe='/%:@!$&\'()*+,;=-._~')
        if p.query:
            target += '?' + quote(p.query, safe='/%?:@!$&\'()*+,;=-._~')
        connection.request(method, target, body=body, headers={'Connection': 'close', 'Accept-Encoding': 'identity'})
        return connection, connection.getresponse()
    except BaseException:
        connection.close()
        raise


def download(url, destination, limit):
    deadline = time.monotonic() + 120
    for hop in range(4):
        conn, response = _open(url, 'GET', None, deadline)
        try:
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader('location')
                if hop == 3 or not location:
                    raise ValueError('redirect_limit')
                url = urljoin(url, location)
                continue
            if response.status != 200 or response.getheader('content-encoding', 'identity').lower() not in ('', 'identity'):
                raise ValueError('download_response_invalid')
            declared = response.getheader('content-length')
            if declared and int(declared) > limit:
                raise ValueError('file_too_large')
            count = 0
            with destination.open('wb') as stream:
                while block := response.read1(65536):
                    _remaining(deadline)
                    count += len(block)
                    if count > limit:
                        raise ValueError('file_too_large')
                    stream.write(block)
            if declared and count != int(declared):
                raise ValueError('incomplete_file')
            return count
        finally:
            response.close()
            conn.close()


def put_part(url, block):
    if urlsplit(url).scheme != 'https':
        raise ValueError('upload_requires_https')
    conn, response = _open(url, 'PUT', block, time.monotonic() + 45)
    try:
        if response.status not in (200, 201, 204):
            raise ValueError('part_upload_failed')
    finally:
        response.close()
        conn.close()


