"""Bound multipart requests before file spooling, including chunked uploads."""
from fastapi import HTTPException
from starlette.responses import JSONResponse

MAX_BODY = 11 * 1024 * 1024


class ServicesUploadLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope.get('path', '').startswith('/servicios/'):
            return await self.app(scope, receive, send)
        raw = dict(scope.get('headers', [])).get(b'content-length')
        if raw:
            try:
                length = int(raw)
                if length < 0 or length > MAX_BODY:
                    raise ValueError()
            except ValueError:
                return await JSONResponse({'detail': 'La carga supera el límite permitido'}, status_code=413,
                    headers={'Cache-Control': 'private, no-store'})(scope, receive, send)
        total = 0
        async def bounded():
            nonlocal total
            message = await receive()
            total += len(message.get('body', b''))
            if total > MAX_BODY:
                raise HTTPException(413, 'La carga supera el límite permitido', headers={'Cache-Control': 'private, no-store'})
            return message
        return await self.app(scope, bounded, send)
