"""Disposable PostgreSQL: forced RLS, idempotent queue and two competing workers."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from backend.db.core import Base_CORE, MSP, Condominio, Casa, Usuario, Visita, UserTenantScope, ScopeStatus, AccessLevel, WebPushSubscription, WebPushDelivery
from backend.core.tenant.context import _set_postgres_tenant
from backend.services import webpush_notifications as push


@pytest.mark.integration
def test_webpush_rls_and_concurrent_workers(monkeypatch):
    url = os.getenv("AXS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL with a non-bypass role")
    engine = create_engine(url)
    schema = "axs_push_" + uuid.uuid4().hex[:12]
    scoped = engine.execution_options(schema_translate_map={None:schema})
    factory = sessionmaker(bind=scoped)
    entered, release = Event(), Event()
    for key,value in {"AXS_WEB_PUSH_ENABLED":"true","AXS_WEB_PUSH_CONDOMINIOS":"a,b","AXS_WEB_PUSH_VAPID_PUBLIC_KEY":"synthetic","AXS_WEB_PUSH_VAPID_PRIVATE_KEY":"synthetic","AXS_WEB_PUSH_VAPID_SUBJECT":"mailto:test@example.com"}.items():
        monkeypatch.setenv(key,value)
    try:
        with engine.begin() as connection:
            assert not connection.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")).scalar_one()
            connection.execute(text(f"CREATE SCHEMA {schema}"))
        tables = [MSP,Condominio,Casa,Usuario,UserTenantScope,Visita]
        Base_CORE.metadata.create_all(scoped,tables=[model.__table__ for model in tables])
        migration=Path("migrations/20261210_webpush_app.sql").read_text().replace("public.",schema+".").replace("BEGIN;","").replace("COMMIT;","")
        with engine.begin() as connection:
            role=connection.execute(text("SELECT current_user")).scalar_one()
            # Exercise the shipped migration twice, including its RLS policies.
            for _ in range(2):
                for statement in migration.replace("TO axs_core_app",'TO "'+role.replace('"','""')+'"').split(';'):
                    if statement.strip():connection.execute(text(statement))
        with factory() as db:
            db.add(MSP(msp_id="m",nombre="Synthetic"));db.flush()
            db.add_all([Condominio(condominio_id=t,msp_id="m",nombre=t) for t in ("a","b")]);db.flush()
            db.add(Casa(casa_id="house",condominio_id="a",numero="101"));db.flush()
            db.add(Usuario(usuario_id="resident",email="r@example.test",rol="RESIDENTE",condominio_id="a",casa_id="house",casa_unidad="101"));db.flush()
            db.add(UserTenantScope(usuario_id="resident",tenant_id="a",estado=ScopeStatus.ACTIVO,access_level=AccessLevel.RESIDENTE));db.commit()
        with engine.begin() as connection:
            for table in ("visitas",):
                connection.execute(text(f"ALTER TABLE {schema}.{table} ENABLE ROW LEVEL SECURITY"))
                connection.execute(text(f"ALTER TABLE {schema}.{table} FORCE ROW LEVEL SECURITY"))
                connection.execute(text(f"CREATE POLICY tenant ON {schema}.{table} USING (condominio_id=current_setting('app.tenant_id',true)) WITH CHECK (condominio_id=current_setting('app.tenant_id',true))"))
        now = datetime.utcnow()
        with factory() as db:
            _set_postgres_tenant(db,"a")
            db.add(WebPushSubscription(subscription_id="device",condominio_id="a",usuario_id="resident",casa_id="house",subscription={"endpoint":"synthetic"},enabled=True,include_name=False,subscribed_at=now-timedelta(minutes=1)))
            visit=Visita(visita_id="v",condominio_id="a",casa_unidad="101",destino_id="house",destino_tipo="vivienda",nombre_visitante="Synthetic",estado="entrada_registrada",entrada_registrada_en=now)
            db.add(visit);db.flush();push.enqueue_movement(db,visit);push.enqueue_movement(db,visit);db.commit()
            assert db.query(WebPushDelivery).count()==1
        with factory() as db:
            assert db.query(WebPushDelivery).count()==0
            _set_postgres_tenant(db,"b")
            assert db.query(WebPushSubscription).count()==db.query(WebPushDelivery).count()==0
        def slow_sender(*args):
            entered.set();assert release.wait(15)
        def first():
            with factory() as db:return push.deliver_pending(db,"a",sender=slow_sender)
        with ThreadPoolExecutor(max_workers=2) as pool:
            future=pool.submit(first)
            try:
                assert entered.wait(15)
                with factory() as db:assert push.deliver_pending(db,"a",sender=lambda *args:pytest.fail("Second worker sent duplicate"))==0
            finally:release.set()
            assert future.result(timeout=20)==1
        with factory() as db:
            _set_postgres_tenant(db,"a")
            assert db.query(WebPushDelivery).one().status=="accepted"
    finally:
        with engine.begin() as connection:connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        engine.dispose()
