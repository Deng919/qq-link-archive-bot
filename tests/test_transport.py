import asyncio
import json
import socket


def test_real_local_websocket_receives_and_archives_c2c(tmp_path):
    import websockets
    from qq_link_archive import ArchiveService, Store
    from qq_link_archive.bot import Bot
    from qq_link_archive.qq import Gateway
    observed = []
    class QQ:
        async def token(self):
            return 'fake-token'
        async def reply(self, owner, content, msg_id, msg_seq):
            observed.append((owner, content, msg_id, msg_seq))
    async def run():
        store = Store(tmp_path / 'transport.sqlite')
        qq = QQ()
        bot = Bot(ArchiveService(store), qq, allowed=('alice',))
        gateway = Gateway(qq, bot)
        async def server(conn):
            await conn.send(json.dumps({'op': 10, 'd': {'heartbeat_interval': 1000}}))
            identify = json.loads(await conn.recv())
            assert identify['op'] == 2 and identify['d']['token'] == 'QQBot fake-token'
            await conn.send(json.dumps({'op': 0, 's': 1, 't': 'READY', 'd': {'session_id': 'local-session'}}))
            await conn.send(json.dumps({'op': 0, 's': 2, 't': 'C2C_MESSAGE_CREATE', 'd': {'id': 'native-message', 'author': {'user_openid': 'alice'}, 'content': '资料 https://example.com/native'}}))
            await asyncio.sleep(0.05)
        async with websockets.serve(server, '127.0.0.1', 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            async with websockets.connect(f'ws://127.0.0.1:{port}') as conn:
                await asyncio.wait_for(gateway.session(conn), 3)
        await bot.process_one()
        assert store.list('alice')[0]['url'] == 'https://example.com/native'
        assert observed[0][0] == 'alice' and observed[0][2:] == ('native-message', 1)
    asyncio.run(run())


def test_pinned_tls_connects_to_checked_ip_but_verifies_original_hostname(monkeypatch):
    from qq_link_archive.fetch import _PinnedHTTPS
    import ssl
    targets = []
    hostnames = []
    class Sock:
        def close(self):
            pass
    def create(address, timeout):
        targets.append(address)
        return Sock()
    class TLS:
        def wrap_socket(self, sock, server_hostname):
            hostnames.append(server_hostname)
            return sock
    monkeypatch.setattr(socket, 'create_connection', create)
    monkeypatch.setattr(ssl, 'create_default_context', lambda **kwargs: TLS())
    connection = _PinnedHTTPS('example.com', 443, '93.184.216.34', 5)
    connection.connect()
    connection.close()
    assert targets == [('93.184.216.34', 443)]
    assert hostnames == ['example.com']


def test_full_inbox_does_not_advance_resume_cursor(tmp_path):
    import pytest
    from qq_link_archive import ArchiveService, Store
    from qq_link_archive.bot import Bot
    from qq_link_archive.qq import Gateway
    store = Store(tmp_path / 'full.sqlite')
    bot = Bot(ArchiveService(store), None, allowed=('alice',))
    for n in range(200):
        store.enqueue('alice', str(n), 'https://example.com', 0)
    gateway = Gateway(None, bot)
    gateway.sequence = 200
    incoming = {'op': 0, 's': 201, 't': 'C2C_MESSAGE_CREATE', 'd': {'id': 'next', 'author': {'user_openid': 'alice'}, 'content': 'https://example.com'}}
    with pytest.raises(OverflowError):
        asyncio.run(gateway.dispatch(None, incoming))
    assert gateway.sequence == 200
