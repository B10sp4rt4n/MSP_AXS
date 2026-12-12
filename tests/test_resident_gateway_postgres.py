"""Disposable localhost PostgreSQL: canonical inner commits remain atomic."""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from urllib.parse import urlsplit

import pytest
from fastapi import Request
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend import resident_gateway as gateway
from backend.db.core import Base_CORE, MSP, Condominio, Casa, Usuario, UserTenantScope, ScopeStatus, AccessLevel, Visita, EventOutbox
from backend.routers import preregistro_router


def test_postgres_atomic_retry_rollback_and_forced_rls(db_gov_session, monkeypatch):
    url = os.getenv("AXS_GATEWAY_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL not configured")
    if urlsplit(url).hostname not in ("localhost", "127.0.0.1"):
        pytest.fail("Only disposable localhost PostgreSQL is accepted")
    engine = create_engine(url, pool_size=4)
    Base_CORE.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(MSP(msp_id="synthetic-gateway-msp", nombre="Synthetic")); db.flush()
        db.add(Condominio(condominio_id=gateway.TENANT,nombre="Synthetic",msp_id="synthetic-gateway-msp")); db.flush()
        db.add(Casa(casa_id=gateway.HOUSE,condominio_id=gateway.TENANT,numero="Pensamientos 36")); db.flush()
        db.add(Usuario(usuario_id=gateway.RESIDENT,clerk_id=gateway.OPERATIONAL_SUBJECT,
            email="synthetic@example.test",rol="RESIDENTE",condominio_id=gateway.TENANT,
            casa_id=gateway.HOUSE,casa_unidad="Pensamientos 36")); db.flush()
        db.add(UserTenantScope(usuario_id=gateway.RESIDENT,tenant_id=gateway.TENANT,
            access_level=AccessLevel.RESIDENTE,estado=ScopeStatus.ACTIVO)); db.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE resident_gateway_operations ENABLE ROW LEVEL SECURITY")
        conn.exec_driver_sql("ALTER TABLE resident_gateway_operations FORCE ROW LEVEL SECURITY")
        conn.exec_driver_sql("CREATE POLICY gateway_ci_scope ON resident_gateway_operations USING (condominio_id=current_setting('app.tenant_id',true)) WITH CHECK (condominio_id=current_setting('app.tenant_id',true))")
    monkeypatch.setattr(gateway,"engine_core",engine)
    monkeypatch.setattr(preregistro_router,"puede_ejecutar_accion",lambda **kw:(True,"synthetic"))
    request = Request({"type":"http","headers":[(b"authorization",b"Bearer synthetic-ci-session")]})
    operation = str(uuid4())
    def run(op, fail=False):
        with gateway.atomic_creation() as db:
            user=db.query(Usuario).filter_by(usuario_id=gateway.RESIDENT).one()
            result=gateway.create_invitation(gateway.InvitationInput(nombre_visitante="Synthetic Concurrent",
                tipo_visita="visita_personal",operation_id=op),request,db,db_gov_session,user)
            if fail: raise RuntimeError("synthetic response failure after canonical commit")
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(run,[operation,operation]))
    assert results[0]["visita_id"] == results[1]["visita_id"]
    with Session(engine) as db:
        assert db.query(Visita).count() == 1
        assert db.query(EventOutbox).count() == 2
    with pytest.raises(RuntimeError): run(str(uuid4()),fail=True)
    with Session(engine) as db:
        assert db.query(Visita).count() == 1
        assert db.query(EventOutbox).count() == 2
        db.execute(text("SELECT set_config('app.tenant_id','foreign',true)"))
        assert db.query(gateway.InvitationOperation).count() == 0
        db.execute(text("SELECT set_config('app.tenant_id',:tenant,true)"),{"tenant":gateway.TENANT})
        assert db.query(gateway.InvitationOperation).count() == 1
    engine.dispose()
