"""Exact gateway, real HTTP routing; network POST replaced by local signed receiver."""
from uuid import uuid4
import pytest
import os
import httpx
from backend import resident_gateway as gateway
from backend.db.core import Visita, EventOutbox
from backend.services.ecc_demand import WAKE_PATH, WakeVerifier
from tests.test_resident_gateway import linked,headers

@pytest.mark.skipif(os.getenv("AXS_ECC_ROLE")!="gateway" or os.getenv("AXS_ECC_DEMAND_ENABLED")!="true",reason="Dedicated ECC active profile")
def test_gateway_active_hint_only_after_durable_operation(linked,monkeypatch):
    assert any(m.cls.__name__=="DemandHintMiddleware" for m in gateway.app.user_middleware)
    original=httpx.AsyncClient
    calls=[]
    verifier=WakeVerifier("synthetic-credential-not-live-0123456789")
    def receive(request):
        assert request.url.path==WAKE_PATH
        assert verifier.verify(request.headers)
        assert request.content==b""
        assert linked.db.query(Visita).count()==1
        assert linked.db.query(EventOutbox).count()==2
        calls.append(True)
        return httpx.Response(200,json={"degraded":False,"pending":False})
    def transport(**kwargs):
        return original(**kwargs,transport=httpx.MockTransport(receive))
    monkeypatch.setattr(httpx,"AsyncClient",transport)
    assert linked.client.get("/health").status_code==200
    assert calls==[]
    op={"nombre_visitante":"Synthetic ECC","tipo_visita":"visita_personal","operation_id":str(uuid4())}
    result=linked.client.post("/preregistro/crear",json=op,headers=headers(linked))
    assert result.status_code==200
    assert calls==[True]
    # The actual linked resident's repeated idempotent operation does not re-enqueue.
    again=linked.client.post("/preregistro/crear",json=op,headers=headers(linked))
    assert again.status_code==200
    assert again.json()["visita_id"]==result.json()["visita_id"]
    assert linked.db.query(EventOutbox).count()==2
