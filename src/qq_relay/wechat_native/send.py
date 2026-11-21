"""One native attempt per durable outgoing record. Confirm with local server ID."""
import hashlib
from pathlib import Path
import time
import xml.etree.ElementTree as ET
from ..channels import ChannelError

AGENTS=Path(__file__).parent


def send_native(backend, *, content=None, path=None, info=None):
    import frida,pefile
    from .backend import DLL_PATH
    backend.guard()
    file_mode=path is not None
    if not file_mode and (not isinstance(content,str) or not content or '\0' in content or len(content.encode())>4095):
        raise ChannelError('invalid_text_length')
    if file_mode:
        path=Path(path).resolve()
        if not path.is_file() or path.stat().st_size==0:raise ChannelError('invalid_file')
        expected_size=path.stat().st_size
        with path.open('rb') as f:expected_md5=hashlib.file_digest(f,'md5').hexdigest()
    db=backend.db;target=backend.peer
    keys={(m['shard'],m['local_id']) for m in db.get_messages(target,limit=100)}
    pe=pefile.PE(str(DLL_PATH),fast_load=True)
    rvas=(0x2c2e100,0x776931c,0x7769360,0x1dd0,0x462720,0x7023d0,0x1760ac0) if file_mode else (0x56f8550,0x7022b0,0x1760ac0,0x1075e0,0x462720)
    expected=[{'rva':r,'hex':pe.get_data(r,24).hex()} for r in rvas]
    session=frida.attach(backend.pid)
    script=session.create_script((AGENTS/('file-agent.js' if file_mode else 'text-agent.js')).read_text(encoding='utf-8'))
    script.load();started=time.time();called=False;result=None
    try:
        backend.guard()
        if file_mode:
            called=True;script.exports_sync.start(target,str(path),expected,True)
        else:
            script.exports_sync.check(expected)
            called=True;script.exports_sync.send_text(target,content,expected)
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            native=script.exports_sync.status()
            if native.get('nativeError') or native.get('errorType'):
                raise ChannelError('native_exception',uncertain=True)
            backend.guard()
            if not native.get('entered') or (file_mode and not native.get('submitted')):
                time.sleep(.5)
                continue
            for message in db.get_messages(target,limit=100):
                if ((message['shard'],message['local_id']) in keys
                        or message['sender_username']!=backend.owner or message['create_time']<started-3):continue
                if file_mode:
                    text=message.get('content','')
                    if not isinstance(text,str) or len(text)>2*1024*1024:continue
                    try:
                        root=ET.fromstring(text);app=root if root.tag=='appmsg' else root.find('appmsg')
                        if app is None or app.findtext('type')!='6' or app.findtext('title')!=path.name:continue
                        if int(app.findtext('appattach/totallen') or -1)!=expected_size:continue
                        if (app.findtext('md5') or app.findtext('appattach/md5'))!=expected_md5:continue
                    except (ValueError,ET.ParseError):continue
                elif message['content']!=content:continue
                row=db.get_message_row(target,message['local_id'],shard=message['shard'])
                if row and int(row.get('server_id') or 0)>0:
                    result={'verified':True};break
            if result:break
            time.sleep(.5)
        if not result:raise ChannelError('send_unconfirmed',uncertain=True)
        return result
    except ChannelError:raise
    except Exception:raise ChannelError('native_unavailable',uncertain=called) from None
    finally:
        try:
            native=script.exports_sync.status()
            # Keep the hook armed for the entire attempt. At timeout (or an
            # earlier guard failure), cancel only if JS atomically confirms the
            # task has not entered; a race must preserve native ownership.
            if not file_mode and called and not native.get('entered'):
                try: script.exports_sync.cancel()
                except Exception: pass
                native=script.exports_sync.status()
            safe=(not native.get('uncertainOwnership') and (native.get('finished') or not native.get('entered'))) if file_mode else (
                native.get('disposed') or not called or (native.get('nativeError') and native.get('holderOwned') and native.get('callbackReferences')==1))
            if safe:
                if called:script.exports_sync.release()
                script.unload()
            else:script.eternalize()
        finally:session.detach()
