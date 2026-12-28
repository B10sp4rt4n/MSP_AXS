"""Local-only real PostgreSQL, active ECC, independent CORE / EVENT RLS."""
import asyncio
from contextlib import suppress
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
import os
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import NullPool
from backend.core.tenant.context import _set_postgres_tenant
from backend.core.event.registry import verificar_integridad_evento
from backend.core.recovery_gate import RecoveryGuard
from backend.core.aup_runtime_blocks import AUPSessionGuard
from backend.core.auth.jwt import create_access_token
from backend.db.core import Base_CORE, MSP, Condominio, Casa, Usuario, Visita, EventOutbox, SecurityOutbox
from backend.db.event import Base_EVENT, Event
from backend.services import visita_service, security_outbox
from backend.services.event_outbox import contexto_evento, encolar_evento, enviar_ciclo
from backend.services.ecc_demand import WAKE_PATH, signed_headers, IdleWatchdog, DemandRunner
from backend.services.ecc_demand_runtime import wire_web, wire_gateway

ENV={"AXS_ECC_DEMAND_ENABLED":"true","AXS_ECC_IDLE_WATCHDOG_VERIFIED":"true",
     "AXS_ECC_WEB_ALWAYS_ON_VERIFIED":"true","AXS_ECC_IDLE_600_APPROVED":"true",
     "AXS_ECC_ROLE":"web","AXS_ECC_WAKE_SECRET":"synthetic-credential-not-live-0123456789",
     "AXS_MUSE_SOURCE_ENABLED":"false","AXS_MUSE_PUBLISH_ENABLED":"false"}
SECRET=ENV["AXS_ECC_WAKE_SECRET"]

@pytest.fixture
def lab(monkeypatch):
    url=os.getenv("AXS_TEST_POSTGRES_URL")
    if not url: pytest.skip("Disposable localhost PostgreSQL required")
    assert urlsplit(url).hostname in ("localhost","127.0.0.1")
    suffix=uuid4().hex[:10]
    c,e="ecc_c_"+suffix,"ecc_e_"+suffix
    root=create_engine(url,poolclass=NullPool)
    core=root.execution_options(schema_translate_map={None:c})
    ev=root.execution_options(schema_translate_map={None:e})
    cf,ef=sessionmaker(bind=core),sessionmaker(bind=ev)
    with root.begin() as con:
        assert not con.execute(text("select rolsuper or rolbypassrls from pg_roles where rolname=current_user")).scalar_one()
        con.execute(text(f"create schema {c}"));con.execute(text(f"create schema {e}"))
    Base_CORE.metadata.create_all(core,tables=[MSP.__table__,Condominio.__table__,Casa.__table__,Usuario.__table__,Visita.__table__,EventOutbox.__table__,SecurityOutbox.__table__])
    Base_EVENT.metadata.create_all(ev)
    with cf() as db:
        db.add(MSP(msp_id="test",nombre="Synthetic"));db.flush()
        db.add_all([Condominio(condominio_id=t,msp_id="test",nombre=t) for t in ("a","b")]);db.commit()
    with root.begin() as con:
        for table in ("visitas","event_outbox"):
            con.execute(text(f"alter table {c}.{table} enable row level security"))
            con.execute(text(f"alter table {c}.{table} force row level security"))
            con.execute(text(f"create policy tenant on {c}.{table} using (condominio_id=current_setting('app.tenant_id',true)) with check (condominio_id=current_setting('app.tenant_id',true))"))
        con.execute(text(f"alter table {c}.security_outbox enable row level security"))
        con.execute(text(f"alter table {c}.security_outbox force row level security"))
        con.execute(text(f"create policy security on {c}.security_outbox using (true) with check (payload->>'tenant_id'='PLATFORM_SECURITY' and payload->>'event_uid'=event_uid and payload->>'accion'='denegar' and payload->>'resultado'='denegado')"))
        con.execute(text(f"alter table {e}.events_aup enable row level security"))
        con.execute(text(f"alter table {e}.events_aup force row level security"))
        con.execute(text(f"create policy tenant on {e}.events_aup using (tenant_id=current_setting('app.tenant_id',true)) with check (tenant_id=current_setting('app.tenant_id',true))"))
    monkeypatch.setattr(security_outbox,"SessionFactory",cf)
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    def counts():
        pending=0;ledger=0
        with cf() as db:
            assert db.query(EventOutbox).count()==0 # no tenant context
            for tenant in ("a","b"):
                _set_postgres_tenant(db,tenant)
                pending+=db.query(EventOutbox).filter(EventOutbox.delivered_at.is_(None)).count()
            pending+=db.query(SecurityOutbox).filter(SecurityOutbox.delivered_at.is_(None)).count()
        with ef() as db:
            assert db.query(Event).count()==0
            for tenant in ("a","b","PLATFORM_SECURITY"):
                _set_postgres_tenant(db,tenant)
                rows=db.query(Event).all()
                assert all(r.tenant_id==tenant and verificar_integridad_evento(r) for r in rows)
                ledger+=len(rows)
        return pending,ledger
    yield SimpleNamespace(core=core,cf=cf,ef=ef,counts=counts,root=root)
    with root.begin() as con:
        con.execute(text(f"drop schema {c} cascade"));con.execute(text(f"drop schema {e} cascade"))
    root.dispose()

def add(lab,tenant,uid,rollback=False):
    with lab.core.begin() as connection:
        with Session(bind=connection,join_transaction_mode="create_savepoint",expire_on_commit=False) as db:
            _set_postgres_tenant(db,tenant)
            encolar_evento(db,tenant,uid,contexto_evento(SimpleNamespace(usuario_id="synthetic"),"test-only"))
            db.commit()
            if rollback: connection.rollback()

def test_real_pg_web_gateway_denial_recovery_and_replay(lab,monkeypatch):
    async def run():
        web=FastAPI();web.add_middleware(AUPSessionGuard);web.add_middleware(RecoveryGuard)
        @web.get("/health")
        def health():return {"ok":True}
        @web.post("/business/{uid}")
        def business(uid:str): add(lab,"a",uid);return {"ok":True}
        assert wire_web(web,lab.cf,lab.ef)
        scans=[];sent=[]
        # Track real DB connections opened by worker/requests independently of HTTP.
        @event.listens_for(lab.root,"connect")
        def connect(dbapi_connection,record):scans.append(1)
        token=create_access_token("synthetic","GUARDIA")
        auth={"Authorization":"Bearer "+token}
        async with AsyncClient(transport=ASGITransport(app=web),base_url="https://local.invalid") as wc:
            for _ in range(3):assert (await wc.get("/health")).status_code==200
            assert (await wc.post(WAKE_PATH)).status_code==401
            assert not scans
            assert (await wc.post("/business/w",headers=auth)).status_code==200
            assert lab.counts()==(0,1)
            # Real AUP denial remains durable and is immediately relayed.
            assert (await wc.post("/business/denied")).status_code==401
            assert lab.counts()==(0,2)
            gw=FastAPI()
            async def send(url,headers):
                assert lab.counts()[0] in (0,1)
                sent.append(1)
                res=await wc.post(WAKE_PATH,headers=headers)
                assert res.status_code==200
            monkeypatch.setenv("AXS_ECC_ROLE","gateway")
            monkeypatch.setenv("AXS_ECC_WAKE_URL","https://local.invalid"+WAKE_PATH)
            assert wire_gateway(gw,send_wake=send)
            @gw.post("/op/{uid}")
            def operation(uid:str,rollback:bool=False):add(lab,"b",uid,rollback);return {"ok":not rollback}
            async with AsyncClient(transport=ASGITransport(app=gw),base_url="https://gateway.invalid") as gc:
                assert (await gc.post("/op/g")).status_code==200
                assert lab.counts()==(0,3)
                assert (await gc.post("/op/n?rollback=true")).status_code==200
                assert lab.counts()==(0,3)
            assert len(sent)==2
            monkeypatch.setenv("AXS_ECC_ROLE","web")
            # Durable event without a hint, then recovery locked. No delivery.
            add(lab,"b","lost")
            assert lab.counts()==(1,3)
            monkeypatch.setenv("AXS_RECOVERY_INCIDENT",str(uuid4()))
            r=await wc.post(WAKE_PATH,headers=signed_headers(SECRET))
            assert r.status_code==503 and r.json()["pending"] is None
            assert lab.counts()==(1,3)
            monkeypatch.delenv("AXS_RECOVERY_INCIDENT")
            # Real scan via startup recovery and signed replays.
            auth2=signed_headers(SECRET)
            assert (await wc.post(WAKE_PATH,headers=auth2)).status_code==200
            assert lab.counts()==(0,4)
            assert (await wc.post(WAKE_PATH,headers=auth2)).status_code==401
            assert lab.counts()==(0,4)
    asyncio.run(run())

def test_real_pg_missing_hint_timer_recovers_and_no_idle_spin(lab):
    async def run():
        calls=[]
        def cycle(obs):
            calls.append(1);enviar_ciclo(lab.cf,lab.ef,observation=obs)
        w=IdleWatchdog(DemandRunner(cycle),idle_seconds=.5,retry_seconds=.05)
        task=asyncio.create_task(w.run())
        try:
            deadline=asyncio.get_running_loop().time()+3
            while w.runner.last is None:
                assert asyncio.get_running_loop().time()<deadline
                await asyncio.sleep(.01)
            assert len(calls)==1
            add(lab,"a","lost-hint")
            assert lab.counts()==(1,0)
            while lab.counts()!=(0,1):
                assert asyncio.get_running_loop().time()<deadline
                await asyncio.sleep(.02)
            assert len(calls)==2
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
    asyncio.run(run())
