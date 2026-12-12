import json

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse
from backend.core import resident_operation_proxy as proxy


@pytest.mark.parametrize("method,path,expected", [
    ("POST","/preregistro/crear",True), ("GET","/preregistro/qr/VIS-123",True),
    ("GET","/visitas/mis-visitas/condo_abc",True), ("PATCH","/visitas/VIS-1/cancelar",True),
    ("GET","/condominios/condo_abc/reglas-acceso",True),
    ("POST","/solicitudes-acceso/condo_abc/request-1/respuesta",True),
    ("GET","/qr/validar/VIS-1/token",False), ("POST","/visitas/entrada/condo_abc",False),
    ("GET","/visitas/movimientos-residente/condo_abc",False), ("POST","/auth/login",False),
    ("PUT","/condominios/condo_abc/reglas-acceso",False), ("GET","/servicios/contextos",False),
])
def test_proxy_has_an_explicit_resident_route_boundary(method, path, expected):
    assert proxy.candidate(method, path) == expected


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.setenv("AXS_RESIDENT_OPERATIONS_ENABLED", "true")
    app = FastAPI()
    app.add_middleware(proxy.ResidentOperationProxy)
    @app.post("/preregistro/crear")
    async def local(request: Request):
        return {"source":"pilot", "body":await request.json()}
    return TestClient(app)


def test_selected_resident_posts_exact_body_and_token_to_real_operation(transport, monkeypatch):
    monkeypatch.setattr(proxy, "selected", lambda request: True)
    calls=[]
    async def remote(request, content):
        calls.append((request.headers["Authorization"],json.loads(content)))
        return JSONResponse({"source":"operational", "visita_id":"VIS-caseta"})
    monkeypatch.setattr(proxy,"forward",remote)
    data={"operation_id":"same-request", "nombre_visitante":"Synthetic"}
    response=transport.post("/preregistro/crear",json=data,headers={"Authorization":"Bearer synthetic"})
    assert response.json()["source"] == "operational"
    assert calls == [("Bearer synthetic",data)]


def test_other_accounts_keep_their_source_and_body(transport, monkeypatch):
    monkeypatch.setattr(proxy,"selected",lambda request: False)
    response=transport.post("/preregistro/crear",json={"name":"Synthetic"})
    assert response.json() == {"source":"pilot", "body":{"name":"Synthetic"}}


def test_operational_outage_never_creates_a_pilot_qr(transport, monkeypatch):
    monkeypatch.setattr(proxy,"selected",lambda request: True)
    async def unavailable(*args): raise TimeoutError("private endpoint and token")
    monkeypatch.setattr(proxy,"forward",unavailable)
    response=transport.post("/preregistro/crear",json={"name":"Synthetic"})
    assert response.status_code == 503
    assert "pilot" not in response.text and "private endpoint" not in response.text
    assert "no-store" in response.headers["cache-control"]


def test_proxy_rejects_changed_binding_and_oversized_body(transport, monkeypatch):
    def denied(request): raise HTTPException(403,"Vivienda cambiada")
    monkeypatch.setattr(proxy,"selected",denied)
    assert transport.post("/preregistro/crear",json={}).status_code == 403
    monkeypatch.setattr(proxy,"selected",lambda request: True)
    assert transport.post("/preregistro/crear",content=b"x"*32769).status_code == 413


def test_gateway_destination_is_pinned(monkeypatch):
    monkeypatch.setenv("AXS_RESIDENT_OPERATIONS_URL", "https://"+proxy.GATEWAY_HOST)
    assert proxy.gateway_url().endswith(proxy.GATEWAY_HOST)
    for url in ["https://attacker.test", "http://"+proxy.GATEWAY_HOST, "https://"+proxy.GATEWAY_HOST+"/redirect"]:
        monkeypatch.setenv("AXS_RESIDENT_OPERATIONS_URL",url)
        with pytest.raises(RuntimeError): proxy.gateway_url()
