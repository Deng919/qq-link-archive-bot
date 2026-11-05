"""A separate business process communicates solely through HTTP."""
import asyncio
import json
import os
from pathlib import Path
import sys
import httpx
import websockets
from test_relay_api import server, message


def test_independent_process_echoes_text_and_file_over_http(tmp_path, monkeypatch):
    root = Path(__file__).parents[1]
    async def run():
        async with server(tmp_path) as (relay, qq, client):
            from qq_relay.qq import Gateway
            class Token:
                async def token(self): return 'fake'
            original = message(content='  原样 1.2 https://example.org/?x=1!\n')
            async def gateway(conn):
                await conn.send(json.dumps({'op':10,'d':{'heartbeat_interval':1000}}))
                identify = json.loads(await conn.recv())
                assert identify['op'] == 2 and identify['d']['intents'] == 1<<25
                await conn.send(json.dumps({'op':0,'s':1,'t':'READY','d':{'session_id':'fake-session'}}))
                await conn.send(json.dumps(original))
                await asyncio.sleep(.05)
            async with websockets.serve(gateway,'127.0.0.1',0) as listener:
                async with websockets.connect(f'ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}') as ws:
                    await Gateway(Token(),relay).session(ws)
            env = dict(os.environ, QQ_RELAY_API_KEY=relay.settings.api_key, PYTHONUTF8='1')
            async def example(name, cursor):
                proc = await asyncio.create_subprocess_exec(sys.executable,str(root/'examples'/name),
                    '--url',str(client.base_url).rstrip('/'),'--cursor',str(cursor),'--once',
                    env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                out,err = await asyncio.wait_for(proc.communicate(),10)
                assert proc.returncode == 0, (out,err)
            text_cursor = tmp_path/'text-cursor.json'
            await example('echo.py',text_cursor)
            assert qq.sent[0][1]['content'] == original['d']['content']
            assert json.loads(text_cursor.read_text())['after'] == 1
            # Same durable cursor after process restart must not send twice.
            await example('echo.py',text_cursor)
            assert len(qq.sent) == 1
            attachment = message('file', content='',attachments=[{'filename':'data.bin','url':'https://example.org/file','size':7}])
            relay.enqueue(attachment,'fake-session',3)
            fid = relay.store.event(2)['attachments'][0]['file_id']
            monkeypatch.setattr('qq_relay.files.download',lambda url,path,limit:path.write_bytes(b'abc\x00def'))
            await asyncio.to_thread(relay.files.fetch,relay.store.file(fid))
            file_cursor = tmp_path/'file-cursor.json'
            file_cursor.write_text('{"after":1}')
            await example('files.py',file_cursor)
            assert qq.uploads == [('data.bin',b'abc\x00def')]
            assert qq.sent[1][1]['media'] == {'file_info':'media-1'}
            assert json.loads(file_cursor.read_text())['after'] == 2
    asyncio.run(run())
