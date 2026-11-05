import asyncio
import json
import socket
import pytest


def test_pinned_tls_connects_to_checked_ip_but_verifies_original_hostname(monkeypatch):
    from qq_relay.network import _PinnedHTTPS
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


def test_gateway_without_hello_times_out_and_closes(tmp_path, monkeypatch):
    from qq_relay import qq
    from qq_relay.service import Relay
    from qq_relay.config import Settings
    import websockets
    monkeypatch.setattr(qq, 'HELLO_TIMEOUT', 0.04, raising=False)
    async def run():
        async def silent(conn):
            await conn.wait_closed()
        bot = Relay(Settings(tmp_path, allowed=('a',)), None)
        async with websockets.serve(silent, '127.0.0.1', 0) as server:
            async with websockets.connect(f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}') as ws:
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(qq.Gateway(None, bot).session(ws), 0.3)
                # Inner handshake budget should finish first and close the socket.
                from websockets.protocol import State
                assert ws.state is State.CLOSED
    asyncio.run(run())


def test_missing_heartbeat_ack_closes_connection(tmp_path):
    from qq_relay.qq import Gateway
    from qq_relay.service import Relay
    from qq_relay.config import Settings
    bot = Relay(Settings(tmp_path), None)
    class WS:
        def __init__(self):
            self.sent = []
            self.closed = False
        async def send(self, raw):
            self.sent.append(json.loads(raw))
        async def close(self, **kwargs):
            self.closed = True
    async def run():
        gateway = Gateway(None, bot)
        ws = WS()
        await asyncio.wait_for(gateway.heartbeat(ws, 0.001), 1)
        assert ws.closed and ws.sent[0]['op'] == 1
    asyncio.run(run())
