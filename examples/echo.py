"""Independent HTTP client: echo text exactly; save cursor after successful handling."""
import argparse
import json
import os
from pathlib import Path
import time
import httpx


def options(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--url', default='http://127.0.0.1:17860')
    parser.add_argument('--cursor', type=Path, required=True, help='each independent consumer needs its own cursor file')
    parser.add_argument('--once', action='store_true', help='process one available batch and exit')
    return parser.parse_args()


def checked(response):
    if not response.is_success:
        # Do not print message/raw bodies in diagnostics.
        raise RuntimeError('relay_http_' + str(response.status_code))
    return response


def send(client, body, key):
    row = checked(client.post('/v1/messages', json=body, headers={'Idempotency-Key': key})).json()
    deadline = time.monotonic() + 120
    while row['state'] in ('queued', 'sending') and time.monotonic() < deadline:
        time.sleep(.1)
        row = checked(client.get('/v1/messages/' + row['request_id'])).json()
    if row['state'] != 'sent': raise RuntimeError('send_' + row['state'])


def consume(args, handler):
    key = os.environ.get('QQ_RELAY_API_KEY')
    if not key: raise RuntimeError('set QQ_RELAY_API_KEY first')
    args.cursor.parent.mkdir(parents=True, exist_ok=True)
    after = json.loads(args.cursor.read_text(encoding='utf-8'))['after'] if args.cursor.exists() else 0
    with httpx.Client(base_url=args.url, headers={'Authorization': 'Bearer '+key}, trust_env=False, timeout=130) as client:
        while True:
            batch = checked(client.get('/v1/events', params={'after': after, 'wait': 0 if args.once else 25})).json()
            for event in batch['events']:
                handler(client,event)
                after = event['event_id']
                temp = args.cursor.with_suffix(args.cursor.suffix+'.new')
                temp.write_text(json.dumps({'after': after}), encoding='utf-8')
                temp.replace(args.cursor)
            if args.once: return


def handle(client, event):
    if isinstance(event['content'],str) and event['content']:
        send(client, {'type':'text','reply_to':event['event_id'],'content':event['content']}, 'echo-text-'+str(event['event_id']))


if __name__ == '__main__':
    try: consume(options('Echo QQ text through the local relay API'),handle)
    except KeyboardInterrupt: pass
    except Exception as exc:
        print('Stopped: ' + (str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__))
        raise SystemExit(1)
