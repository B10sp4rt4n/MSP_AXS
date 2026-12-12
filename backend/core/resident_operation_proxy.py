"""Forward only the bound resident's operations; never fall back on failure."""
import os
import re
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from backend.services.resident_live_history import RESIDENT, TENANT, HOUSE

GATEWAY_HOST = "axs-resident-gateway-production.up.railway.app"
ID = r"[A-Za-z0-9_-]+"
ROUTES = {
    "GET": [r"/preregistro/reloj", rf"/preregistro/qr/{ID}", rf"/visitas/mis-visitas/{ID}",
            rf"/visitas/{ID}", rf"/condominios/{ID}/reglas-acceso", rf"/solicitudes-acceso/{ID}(?:/{ID})?"],
    "POST": [r"/preregistro/crear", rf"/solicitudes-acceso/{ID}/{ID}/respuesta"],
    "PATCH": [rf"/visitas/{ID}/(?:cancelar|autorizar)"],
}


def candidate(method, path):
    return any(re.fullmatch(pattern, path) for pattern in ROUTES.get(method, []))


def selected(request):
    from backend.core.auth.dependencies import get_current_user
    from backend.db.core.session import SessionLocal_CORE
    from backend.services.webpush_notifications import authorized_resident
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    with SessionLocal_CORE() as db:
        user = get_current_user(token=token, db=db, request=request)
        if user.usuario_id != RESIDENT:
            return False
        authorized_resident(db, user, tenant=TENANT, house=HOUSE)
        if user.casa_unidad != "Pensamientos 36":
            raise HTTPException(403, "Tu vivienda vinculada ha cambiado")
        return True


def gateway_url():
    value = os.environ["AXS_RESIDENT_OPERATIONS_URL"].rstrip("/")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or parsed.hostname != GATEWAY_HOST or parsed.port
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise RuntimeError("Operational gateway mismatch")
    return value


async def forward(request, content):
    url = gateway_url() + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        response = await client.request(request.method, url, content=content,
            headers={"Authorization": request.headers["Authorization"], "Content-Type": "application/json"})
    if response.status_code >= 500 or 300 <= response.status_code < 400:
        raise HTTPException(502, "Caseta no pudo completar la solicitud. Puedes volver a intentar.")
    try:
        result = response.json()
    except ValueError:
        raise HTTPException(502, "La respuesta operativa no está disponible") from None
    return JSONResponse(result, status_code=response.status_code, headers={"Cache-Control": "private, no-store"})


class ResidentOperationProxy(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if os.getenv("AXS_RESIDENT_OPERATIONS_ENABLED") != "true" or not candidate(request.method, request.url.path):
            return await call_next(request)
        try:
            if not await run_in_threadpool(selected, request):
                return await call_next(request)
            content = bytearray()
            async for chunk in request.stream():
                content.extend(chunk)
                if len(content) > 32768:
                    raise HTTPException(413, "La solicitud es demasiado grande")
            return await forward(request, bytes(content))
        except HTTPException as exc:
            if exc.status_code in (401, 403):
                request.state.security_denial_reason = "RESIDENCE_DENIED"
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                                headers={"Cache-Control": "private, no-store"})
        except Exception:
            return JSONResponse({"detail": "No pudimos conectar con caseta. Vuelve a intentar."},
                                status_code=503, headers={"Cache-Control": "private, no-store"})
