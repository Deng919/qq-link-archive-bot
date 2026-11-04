import asyncio
from contextlib import suppress
import socket
import threading
import time

import pytest


def test_hash_routes_are_distinct_and_both_targets_export(tmp_path):
    from qq_link_archive import ArchiveService, Store
    store = Store(tmp_path / 'hash.sqlite')
    service = ArchiveService(store)
    first = service.ingest('a', 'one', 'https://example.com/#/article/a')
    second = service.ingest('a', 'two', 'https://example.com/#/article/b')
    assert first.items[0]['id'] != second.items[0]['id']
    assert '#/article/b' in store.export('a')


@pytest.mark.parametrize('url', ['https://example.com/?signature=abc!', 'https://example.com/?token=abc.', 'https://example.com/?value=a;', 'https://example.com/?values=a,'])
def test_legal_trailing_url_characters_are_never_guessed_away(tmp_path, url):
    from qq_link_archive import ArchiveService, Store
    item = ArchiveService(Store(tmp_path / 'query.sqlite')).ingest('a', 'one', url).items[0]
    assert item['original_url'] == url
    assert item['url'] == url


def test_slow_http_headers_cannot_exceed_absolute_deadline():
    from qq_link_archive.fetch import _request
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    stop = threading.Event()
    def slow_server():
        with listener:
            conn, _ = listener.accept()
            with conn, suppress(OSError):
                conn.recv(4096)
                for byte in b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 1\r\n\r\nx':
                    if stop.is_set():
                        break
                    conn.sendall(bytes([byte]))
                    time.sleep(0.025)
    thread = threading.Thread(target=slow_server, daemon=True)
    thread.start()
    started = time.monotonic()
    try:
        with pytest.raises((TimeoutError, ValueError, OSError)):
            _request(f'http://example.com:{port}/', '127.0.0.1', started + 0.15)
        assert time.monotonic() - started < 0.6
    finally:
        stop.set()
        thread.join(1)


def test_gateway_without_hello_times_out_and_closes(tmp_path, monkeypatch):
    from qq_link_archive import qq
    from qq_link_archive import ArchiveService, Store
    from qq_link_archive.bot import Bot
    import websockets
    monkeypatch.setattr(qq, 'HELLO_TIMEOUT', 0.04, raising=False)
    async def run():
        async def silent(conn):
            await conn.wait_closed()
        bot = Bot(ArchiveService(Store(tmp_path / 'silent.sqlite')), None, allowed=('a',))
        async with websockets.serve(silent, '127.0.0.1', 0) as server:
            async with websockets.connect(f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}') as ws:
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(qq.Gateway(None, bot).session(ws), 0.3)
                # Inner handshake budget should finish first and close the socket.
                from websockets.protocol import State
                assert ws.state is State.CLOSED
    asyncio.run(run())
