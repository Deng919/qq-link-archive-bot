"""Authenticated loopback HTTP API. No business routing or content transformation."""
import asyncio
import hmac
import json
from aiohttp import web
from .store import RelayError


def create_app(relay):
    @web.middleware
    async def boundary(request, handler):
        expected = ('Bearer ' + relay.settings.api_key).encode()
        if not hmac.compare_digest(request.headers.get('Authorization', '').encode(), expected):
            return web.json_response({'error': 'unauthorized'}, status=401)
        if request.headers.get('Origin') or request.host.split(':')[0] not in ('127.0.0.1', 'localhost'):
            return web.json_response({'error': 'origin_forbidden'}, status=403)
        try:
            return await handler(request)
        except RelayError as exc:
            return web.json_response(dict(error=exc.code, **exc.details), status=exc.status)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            return web.json_response({'error': 'invalid_request'}, status=400)
        except web.HTTPException as exc:
            return web.json_response({'error': 'http_' + str(exc.status)}, status=exc.status)
        except Exception:
            return web.json_response({'error': 'internal_error'}, status=500)

    async def status(request): return web.json_response(relay.status())

    async def events(request):
        after, limit, wait = int(request.query.get('after', 0)), int(request.query.get('limit', 100)), float(request.query.get('wait', 0))
        if after < 0 or not 1 <= limit <= 100 or not 0 <= wait <= 25: raise RelayError('invalid_cursor_or_wait')
        deadline = asyncio.get_running_loop().time() + wait
        while True:
            relay.changed.clear()
            result = relay.store.events(after, limit)
            remaining = deadline - asyncio.get_running_loop().time()
            if result['events'] or remaining <= 0: return web.json_response(result)
            try: await asyncio.wait_for(relay.changed.wait(), remaining)
            except asyncio.TimeoutError: return web.json_response(result)

    async def send(request):
        if request.content_length and request.content_length > 65536: raise RelayError('request_too_large', 413)
        data = bytearray()
        async for block in request.content.iter_chunked(16384):
            data.extend(block)
            if len(data) > 65536: raise RelayError('request_too_large', 413)
        return web.json_response(relay.send(json.loads(data), request.headers.get('Idempotency-Key')), status=202)

    async def message(request): return web.json_response(relay.store.message(request.match_info['rid']))

    async def upload(request):
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name != 'file': raise RelayError('file_field_required')
        row = relay.store.add_file(field.filename or 'file', relay.settings.file_limit,
            field.headers.get('Content-Type', 'application/octet-stream'), state='uploading')
        fid, size = row['file_id'], 0
        part = relay.files.path(fid, '.part')
        try:
            async with asyncio.timeout(120):
                with part.open('xb') as handle:
                    while True:
                        block = await field.read_chunk(65536)
                        if not block: break
                        size += len(block)
                        if size > relay.settings.file_limit: raise RelayError('file_too_large', 413)
                        handle.write(block)
                if await reader.next() is not None: raise RelayError('one_file_required')
            if not size: raise RelayError('empty_file')
            part.replace(relay.files.path(fid))
            relay.store.finish_file(fid, 'ready', size=size)
            return web.json_response({'file_id': fid, 'size': size, 'state': 'ready'}, status=201)
        except BaseException:
            relay.store.finish_file(fid, 'failed', error='upload_incomplete')
            raise
        finally: part.unlink(missing_ok=True)

    async def file(request):
        fid = request.match_info['fid']
        if request.query.get('info') == '1':
            row = relay.store.file(fid)
            return web.json_response({k: v for k, v in row.items() if k != 'url'})
        path, row = relay.files.ready_path(fid)
        return web.FileResponse(path, headers={'Content-Type': 'application/octet-stream', 'X-Content-Type-Options': 'nosniff'})

    app = web.Application(middlewares=[boundary], client_max_size=relay.settings.file_limit + 65536)
    app.add_routes([web.get('/v1/status', status), web.get('/v1/events', events),
        web.post('/v1/messages', send), web.get('/v1/messages/{rid}', message),
        web.post('/v1/files', upload), web.get('/v1/files/{fid}', file)])
    return app
