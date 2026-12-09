"""Bound multipart requests before file spooling, including chunked uploads."""
from fastapi import HTTPException
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

MAX_BODY = 11 * 1024 * 1024


class ServicesUploadLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope.get('path', '').startswith(('/servicios/', '/tesoreria/')):
            return await self.app(scope, receive, send)
        # Authentication/recovery middleware can return before a route executes.
        # Enforce private delivery at the outer boundary for those responses too.
        async def private_send(message):
            if message['type'] == 'http.response.start':
                message = {**message, 'headers': list(message.get('headers', []))}
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'private, no-store'
                headers['X-Content-Type-Options'] = 'nosniff'
            await send(message)
        raw = dict(scope.get('headers', [])).get(b'content-length')
        if raw:
            try:
                length = int(raw)
                if length < 0 or length > MAX_BODY:
                    raise ValueError()
            except ValueError:
                return await JSONResponse({'detail': 'La carga supera el límite permitido'}, status_code=413,
                    headers={'Cache-Control': 'private, no-store'})(scope, receive, private_send)
        total = 0
        async def bounded():
            nonlocal total
            message = await receive()
            total += len(message.get('body', b''))
            if total > MAX_BODY:
                raise HTTPException(413, 'La carga supera el límite permitido', headers={'Cache-Control': 'private, no-store'})
            return message
        return await self.app(scope, bounded, private_send)
