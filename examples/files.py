"""Read incoming file bytes through HTTP and reply using its stable opaque ID."""
import tempfile
import time
from echo import options, consume, checked, send


def handle(client, event, directory):
    for item in event['attachments']:
        if not isinstance(item,dict) or 'file_id' not in item: continue
        fid = item['file_id']
        deadline = time.monotonic()+120
        while True:
            info = checked(client.get('/v1/files/'+fid, params={'info':1})).json()
            if info['state'] == 'ready': break
            if info['state'] not in ('pending','downloading') or time.monotonic() >= deadline:
                raise RuntimeError('attachment_' + info['state'])
            time.sleep(.2)
        # Cache under caller-selected cursor directory, never an untrusted filename.
        with tempfile.TemporaryFile(dir=directory) as file:
            with client.stream('GET','/v1/files/'+fid) as response:
                checked(response)
                for block in response.iter_bytes(65536): file.write(block)
            # A business module may read/transform the bytes here. For unchanged
            # bytes reuse the incoming ID, so retries have the same request body.
        send(client, {'type':'file','reply_to':event['event_id'],'file_id':fid},
            'echo-file-'+str(event['event_id'])+'-'+fid)


if __name__ == '__main__':
    args = options('Echo QQ file bytes through the local relay API')
    try: consume(args, lambda client,event:handle(client,event,args.cursor.parent))
    except KeyboardInterrupt: pass
    except Exception as exc:
        print('Stopped: '+(str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__))
        raise SystemExit(1)
