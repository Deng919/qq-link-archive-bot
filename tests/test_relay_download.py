from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import time
import pytest


def test_streamed_download_exact_bytes_limits_and_private_redirect(tmp_path, monkeypatch):
    from qq_relay import network
    from qq_relay.files import Files
    from qq_relay.store import Store
    from qq_relay.config import Settings
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/redirect':
                self.send_response(302); self.send_header('Location','http://127.0.0.1/private'); self.end_headers(); return
            self.send_response(200); self.send_header('Content-Length','7'); self.end_headers()
            self.wfile.write(b'abc\x00def')
        def log_message(self,*args): pass
    server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    original = network.resolve_public
    def fixture_resolver(url):
        if url.startswith(f'http://fixture.test:{server.server_port}/'): return '127.0.0.1'
        return original(url)
    monkeypatch.setattr(network,'resolve_public',fixture_resolver)
    store = Store(tmp_path/'relay.sqlite'); files = Files(store,Settings(tmp_path))
    try:
        exact = store.add_file('bytes',7,'binary',url=f'http://fixture.test:{server.server_port}/ok')
        files.fetch(exact)
        assert files.ready_path(exact['file_id'])[0].read_bytes() == b'abc\x00def'
        small = store.add_file('small',6,'binary',url=f'http://fixture.test:{server.server_port}/ok')
        files.fetch(small)
        assert store.file(small['file_id'])['state'] == 'failed' and not files.path(small['file_id'],'.part').exists()
        redirect = store.add_file('redirect',7,'binary',url=f'http://fixture.test:{server.server_port}/redirect')
        files.fetch(redirect)
        assert store.file(redirect['file_id'])['state'] == 'failed'
    finally:
        server.shutdown(); server.server_close(); thread.join(2)


def test_slow_headers_obey_absolute_io_deadline(monkeypatch):
    from qq_relay import network
    listener = socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(1)
    port = listener.getsockname()[1]
    stop = threading.Event()
    def slow():
        with listener:
            conn,_ = listener.accept()
            with conn, suppress(OSError):
                conn.recv(4096)
                for byte in b'HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\nx':
                    if stop.is_set(): break
                    conn.sendall(bytes([byte])); time.sleep(.025)
    thread = threading.Thread(target=slow,daemon=True); thread.start()
    monkeypatch.setattr(network,'resolve_public',lambda url:'127.0.0.1')
    started = time.monotonic()
    try:
        with pytest.raises((TimeoutError,ValueError,OSError)):
            network._open(f'http://fixture.test:{port}/','GET',None,started+.15)
        assert time.monotonic()-started < .7
    finally:
        stop.set(); thread.join(2)
