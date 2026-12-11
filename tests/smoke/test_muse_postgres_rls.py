"""Use the actual migration in a disposable non-bypass PostgreSQL schema."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import (AccessLevel, Base_CORE, Casa, Condominio, EventOutbox, MSP,
    MuseBinding, MuseNotice, MusePairing, ScopeStatus, UserTenantScope, Usuario, Visita)
from backend.services.event_outbox import contexto_evento, encolar_visita
from backend.services.muse_dispatch import publish_one, reconcile_one
from backend.services.muse_event_source import collect, prepare_notice
from backend.services.muse_github_publisher import PublicationMatch


@pytest.mark.integration
def test_muse_migration_tenant_isolation_and_exclusive_claim(monkeypatch):
    url = os.getenv("AXS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Requires disposable non-bypass PostgreSQL")
    engine = create_engine(url)
    schema = "axs_muse_" + uuid.uuid4().hex[:12]
    scoped = engine.execution_options(schema_translate_map={None: schema})
    factory = sessionmaker(bind=scoped)
    taken, release = Event(), Event()
    try:
        with engine.begin() as conn:
            role = conn.execute(text("SELECT current_user")).scalar_one()
            assert not conn.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")).scalar_one()
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        tables = [table for table in Base_CORE.metadata.sorted_tables
                  if table.name not in ("muse_bindings", "muse_notices", "muse_pairings")]
        Base_CORE.metadata.create_all(scoped, tables=tables)
        migration = Path("migrations/20261208_muse_notices.sql").read_text()
        migration = migration.replace("public.", schema + ".")
        migration = migration.replace("TO axs_core_app", 'TO "' + role.replace('"', '""') + '"')
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql(migration)
            conn.exec_driver_sql(migration)
        with factory() as db:
            db.add(MSP(msp_id="m", nombre="M"))
            db.flush()
            db.add_all([Condominio(condominio_id=t, msp_id="m", nombre=t) for t in ("a", "b")])
            db.flush()
            for tenant in ("a", "b"):
                db.add(Casa(casa_id="house-"+tenant, condominio_id=tenant, numero="101", tipo="casa"))
                db.add(Usuario(usuario_id="user-"+tenant, email=tenant+"@example.test", rol="RESIDENTE",
                    condominio_id=tenant, casa_id="house-"+tenant, casa_unidad="101"))
            db.flush()
            for tenant in ("a", "b"):
                db.add(UserTenantScope(usuario_id="user-"+tenant, tenant_id=tenant,
                    access_level=AccessLevel.RESIDENTE, estado=ScopeStatus.ACTIVO))
            db.commit()
        with engine.begin() as conn:
            for table in ("visitas", "event_outbox"):
                conn.execute(text(f'ALTER TABLE "{schema}".{table} ENABLE ROW LEVEL SECURITY'))
                conn.execute(text(f'ALTER TABLE "{schema}".{table} FORCE ROW LEVEL SECURITY'))
                conn.execute(text(f'CREATE POLICY tenant ON "{schema}".{table} USING '
                    "(condominio_id = current_setting('app.tenant_id',true)) WITH CHECK "
                    "(condominio_id = current_setting('app.tenant_id',true))"))
        event_ids = {}
        for tenant in ("a", "b"):
            with factory() as db:
                _set_postgres_tenant(db, tenant)
                now = datetime.utcnow()
                db.add(MuseBinding(binding_id="binding-"+tenant, condominio_id=tenant,
                    casa_id="house-"+tenant, usuario_id="user-"+tenant,
                    consented_at=now-timedelta(seconds=4), verified_at=now-timedelta(seconds=3),
                    starts_at=now-timedelta(seconds=2), expires_at=now+timedelta(hours=47)))
                db.add(MusePairing(pairing_id="pair-"+tenant, condominio_id=tenant,
                    casa_id="house-"+tenant, usuario_id="user-"+tenant,
                    code_hash="synthetic", created_at=now, expires_at=now+timedelta(minutes=9),
                    status="awaiting", attempts=0))
                visit = Visita(visita_id="visit-"+tenant, condominio_id=tenant,
                    casa_unidad="101", destino_id="house-"+tenant, destino_tipo="vivienda",
                    nombre_visitante="Visitante ficticio " + tenant,
                    estado="entrada_registrada", entrada_registrada_en=now)
                db.add(visit)
                db.flush()
                event_ids[tenant] = encolar_visita(db, visit, contexto_evento(SimpleNamespace(usuario_id="guard"), "token"))
                db.commit()
                assert collect(db, tenant) == 1
                assert collect(db, tenant) == 0
        with factory() as db:
            _set_postgres_tenant(db, "a")
            assert [row.binding_id for row in db.query(MuseBinding).all()] == ["binding-a"]
            assert [row.binding_id for row in db.query(MuseNotice).all()] == ["binding-a"]
            assert [row.pairing_id for row in db.query(MusePairing).all()] == ["pair-a"]
            for key, value in {"AXS_MUSE_INCLUDE_VISITOR_NAME": "true",
                "AXS_MUSE_PUBLISH_TENANT": "a", "AXS_MUSE_PUBLISH_BINDING": "binding-a",
                "AXS_MUSE_PAIRING_USER": "user-a", "AXS_MUSE_PAIRING_HOME": "house-a"}.items():
                monkeypatch.setenv(key, value)
            notice_id = db.query(MuseNotice).one().notice_id
            message = prepare_notice(db, "a", notice_id)["message"]
            assert "Visitante ficticio a" in message and "Visitante ficticio b" not in message
            assert prepare_notice(db, "b", notice_id) is None
        with factory() as db:
            _set_postgres_tenant(db, "b")
            assert [row.binding_id for row in db.query(MuseBinding).all()] == ["binding-b"]
            assert [row.binding_id for row in db.query(MuseNotice).all()] == ["binding-b"]
            assert [row.pairing_id for row in db.query(MusePairing).all()] == ["pair-b"]

        # Tenant A cannot forge a resident/home from B or reuse B's source event.
        with factory() as db:
            _set_postgres_tenant(db, "a")
            now = datetime.utcnow()
            db.add(MuseBinding(binding_id="cross-home", condominio_id="a", casa_id="house-b",
                usuario_id="user-b", consented_at=now, verified_at=now, starts_at=now,
                expires_at=now+timedelta(hours=1)))
            with pytest.raises(Exception, match="row-level security"):
                db.commit()
            db.rollback()
        with factory() as db:
            _set_postgres_tenant(db, "a")
            now = datetime.utcnow()
            db.add(MuseNotice(notice_id="cross-event", condominio_id="a", binding_id="binding-a",
                event_uid=event_ids["b"], status="queued", created_at=now,
                expires_at=now+timedelta(minutes=1), attempts=0, next_attempt_at=now))
            with pytest.raises(Exception, match="row-level security"):
                db.commit()
            db.rollback()

        class SlowPublisher:
            def publish(self, envelope, *, now, before_write):
                taken.set()
                assert release.wait(15)
                assert before_write()
                return "b" * 40
        def first_worker():
            with factory() as db:
                return publish_one(db, "a", "binding-a", SlowPublisher())
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(first_worker)
            try:
                assert taken.wait(15)
                with factory() as second:
                    assert publish_one(second, "a", "binding-a", SlowPublisher()) == "idle"
            finally:
                release.set()
            assert first.result(timeout=20) == "published"

        # The lost-PUT-reply reconciliation lease must also survive the
        # transaction boundary and exclude a second PostgreSQL worker.
        with factory() as db:
            _set_postgres_tenant(db, "a")
            notice = db.query(MuseNotice).one()
            notice.status = "uncertain"
            notice.attempted_at = datetime.utcnow()
            notice.next_attempt_at = datetime.utcnow() - timedelta(seconds=1)
            notice.published_at = notice.published_commit = None
            db.commit()
        reconciling, finish = Event(), Event()
        class ReadOnlyHistory:
            def find_publication(self, event_id, *, since):
                reconciling.set()
                assert finish.wait(15)
                return PublicationMatch("b" * 40, datetime.utcnow())
        def first_reconciler():
            with factory() as db:
                return reconcile_one(db, "a", "binding-a", ReadOnlyHistory())
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(first_reconciler)
            try:
                assert reconciling.wait(15)
                with factory() as second:
                    assert reconcile_one(second, "a", "binding-a", ReadOnlyHistory()) == "idle"
                with factory() as other:
                    assert reconcile_one(other, "b", "binding-a", ReadOnlyHistory()) == "idle"
            finally:
                finish.set()
            assert first.result(timeout=20) == "published"
        with factory() as db:
            _set_postgres_tenant(db, "a")
            notice = db.query(MuseNotice).one()
            assert notice.published_commit == "b" * 40
            assert notice.error_code == "reconciled_from_history"
    finally:
        release.set()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
