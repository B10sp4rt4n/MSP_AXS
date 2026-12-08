"""SQL migrations, real runtime role, HTTP handlers and concurrent uploads."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import Base_CORE, EventOutbox, UserTenantScope, ScopeStatus
from backend.db.core.service_models import HousingRelationship
from backend.db.core.service_document_models import ServiceBill, ServiceDocumentVersion, ServiceReceiptAmountGrant, ServiceReceiptAmountOpening, ServiceReceiptReading, ServiceReceiptReadingReview, ServiceUpload
from backend.db.gov import Base_GOV, get_gov_db
from backend.db.core import get_core_db
from backend.services.services_schema import MIGRATED_TABLES, check_schema
from backend.services import service_receipts as service
from tests.test_service_access import seed_service_data
from tests.test_service_receipts import application, enable_controls, enable_storage_limits, command, path, pdf, send
from tests.test_service_receipt_readings import sample_pdf, reading_path
from tests.test_service_receipt_amount_demo import pilot, create_fictional_draft, confirm_fictional_draft, issue_url, recipient_url, inbox_url
from tests.test_reglas_acceso import headers

pytestmark = pytest.mark.integration


@pytest.fixture
def pg_receipts(db_gov_engine, monkeypatch):
    from types import SimpleNamespace
    owner_url, runtime_url = os.getenv('AXS_SERVICES_TEST_OWNER_URL'), os.getenv('AXS_SERVICES_TEST_RUNTIME_URL')
    if not owner_url or not runtime_url:
        pytest.skip('Requires isolated services PostgreSQL owner/runtime URLs')
    schema='axs_receipts_'+uuid.uuid4().hex[:16]
    owner=create_engine(owner_url,connect_args={'options':f'-csearch_path={schema}'})
    runtime=create_engine(runtime_url,connect_args={'options':f'-csearch_path={schema}'})
    gov_schema=schema+'_gov'
    gov_owner=create_engine(owner_url,connect_args={'options':f'-csearch_path={gov_schema}'})
    gov_runtime=create_engine(runtime_url,connect_args={'options':f'-csearch_path={gov_schema}'})
    gov=Session(gov_owner)
    try:
        with owner.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {schema}'))
            conn.execute(text(f'CREATE SCHEMA {gov_schema}'))
        Base_GOV.metadata.create_all(gov_owner)
        with gov_owner.begin() as conn:
            conn.execute(text(f'GRANT USAGE ON SCHEMA {gov_schema} TO axs_core_app'))
            conn.execute(text(f'GRANT SELECT ON ALL TABLES IN SCHEMA {gov_schema} TO axs_core_app'))
        Base_CORE.metadata.create_all(owner,tables=[t for t in Base_CORE.metadata.sorted_tables
                                                   if t.name not in MIGRATED_TABLES])
        root=Path(__file__).parents[2]
        with owner.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
            for name in ['20261130_services_s1.sql','20261130_services_s2.sql','20261207_services_cfe_reading.sql']:
                sql=(root/'migrations'/name).read_text().replace('public.',schema+'.')
                conn.exec_driver_sql(sql,execution_options={'no_parameters':True})
                conn.exec_driver_sql(sql,execution_options={'no_parameters':True})
            review_sql=(root/'migrations/20261208_services_cfe_review.sql').read_text().replace('public.',schema+'.')
            conn.exec_driver_sql(review_sql,execution_options={'no_parameters':True})
            demo_sql=(root/'migrations/20261208_services_cfe_amount_demo.sql').read_text().replace('public.',schema+'.')
            conn.exec_driver_sql(demo_sql,execution_options={'no_parameters':True})
            outbox=(root/'migrations/20260930_event_outbox.sql').read_text().replace('public.',schema+'.')
            conn.exec_driver_sql(outbox,execution_options={'no_parameters':True})
            conn.execute(text(f'GRANT USAGE ON SCHEMA {schema} TO axs_core_app'))
            conn.execute(text(f'GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO axs_core_app'))
            conn.execute(text(f'GRANT UPDATE ON {schema}.condominios_exo TO axs_core_app'))
        with Session(owner) as control:
            seed=seed_service_data(control,gov)
            enable_controls(gov,seed.now)
            enable_storage_limits(control)
            control.execute(text("UPDATE usuarios SET nombre=CASE usuario_id WHEN 'alice' THEN 'Persona ficticia A' WHEN 'bob' THEN 'Persona ficticia B' ELSE usuario_id END"))
            control.commit()
        lock=threading.Lock()
        class Store:
            assets={}
            puts=0
            hook=None
            barrier=None
            read_hook=None
            def put(self,key,content,mime):
                if Store.barrier:
                    Store.barrier.wait(timeout=10)
                if Store.hook:
                    Store.hook()
                with lock:
                    Store.puts+=1
                    if key in Store.assets:
                        raise RuntimeError('already stored')
                    Store.assets[key]=content
            def read(self,key):
                if Store.read_hook:
                    Store.read_hook()
                return Store.assets[key]
            def delete(self,key):
                Store.assets.pop(key,None)
        original_unavailable = service.unavailable
        def diagnostic_unavailable():
            import sys, traceback
            kind, error, tb = sys.exc_info()
            if error is not None:
                print('S2 synthetic dependency failure:', type(error).__name__, str(error))
                print(''.join(traceback.format_tb(tb)))
            return original_unavailable()
        monkeypatch.setattr(service,'unavailable',diagnostic_unavailable)
        monkeypatch.setattr(service,'PrivateServiceStore',Store)
        with Session(runtime) as example:
            app=application(example,gov)
        def core():
            with Session(runtime) as db:
                yield db
        def government():
            with Session(gov_runtime) as db:
                yield db
        app.dependency_overrides[get_core_db]=core
        app.dependency_overrides[get_gov_db]=government
        with TestClient(app) as client:
            yield SimpleNamespace(client=client,store=Store,owner=owner,runtime=runtime,
                                  gov=gov,app=app,scopes=seed.scopes,now=seed.now,schema=schema)
    finally:
        gov.close()
        runtime.dispose()
        gov_runtime.dispose()
        gov_owner.dispose()
        with owner.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS {schema} CASCADE'))
            conn.execute(text(f'DROP SCHEMA IF EXISTS {gov_schema} CASCADE'))
        owner.dispose()


def test_schema_gate_and_complete_runtime_http_cycle(pg_receipts):
    p=pg_receipts
    check_schema(p.runtime)
    body=command()
    first=send(p,body)
    assert first.status_code==200,first.text
    assert send(p,body).json()==first.json()
    response=p.client.get(path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo'),headers=headers('alice','RESIDENTE'))
    assert response.content==pdf()
    with Session(p.runtime) as db:
        _set_postgres_tenant(db,'a')
        assert db.query(ServiceBill).count()==db.query(ServiceDocumentVersion).count()==1
        assert [r.payload['accion'] for r in db.query(EventOutbox).order_by(EventOutbox.created_at).all()]==['document.stage','bill.register','document.read']
        _set_postgres_tenant(db,'b')
        assert db.query(ServiceBill).count()==db.query(ServiceUpload).count()==0


def test_competing_versions_have_one_winner(pg_receipts):
    p=pg_receipts
    body=command()
    assert send(p,body).status_code==200
    p.store.barrier=threading.Barrier(2)
    def replace(_):
        return send(p,{'operation_id':str(uuid.uuid4()),'expected_version':1},url=path(suffix=f'/{body["bill_id"]}/versiones')).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(replace,range(2)))==[200,409]
    with Session(p.runtime) as db:
        _set_postgres_tenant(db,'a')
        assert db.get(ServiceBill,body['bill_id']).current_version==2
        assert db.query(ServiceDocumentVersion).count()==2
        assert db.query(ServiceUpload).filter_by(state='staged').count()==1


def test_cfe_reading_runtime_rls_and_concurrent_creation(pg_receipts, monkeypatch):
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    p = pg_receipts
    check_schema(p.runtime)
    body = command()
    assert send(p, body, file=('fixture.pdf', sample_pdf(), 'application/pdf')).status_code == 200
    url = reading_path(body)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: p.client.post(url, headers=headers('alice', 'RESIDENTE')), range(2)))
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()['period_matches_receipt'] is False
    with Session(p.runtime) as db:
        _set_postgres_tenant(db, 'a')
        assert db.query(ServiceReceiptReading).count() == db.query(ServiceDocumentVersion).count() == 1
        assert sum(r.payload['accion'] == 'document.reading.create' for r in db.query(EventOutbox)) == 1
        _set_postgres_tenant(db, 'b')
        assert db.query(ServiceReceiptReading).count() == 0
    for sql in ("UPDATE service_receipt_readings SET data='{}'", 'DELETE FROM service_receipt_readings'):
        with Session(p.runtime) as db:
            _set_postgres_tenant(db, 'a')
            with pytest.raises(DBAPIError):
                db.execute(text(sql))


def test_cfe_review_runtime_is_append_only_and_scoped_to_active_version(pg_receipts, monkeypatch):
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    monkeypatch.setenv('AXS_SERVICES_CFE_REVIEW_ENABLED', 'true')
    p = pg_receipts
    check_schema(p.runtime)
    body = command()
    assert send(p, body, file=('fixture.pdf', sample_pdf(), 'application/pdf')).status_code == 200
    alice = headers('alice', 'RESIDENTE')
    assert p.client.post(reading_path(body), headers=alice).status_code == 200
    url = reading_path(body, review=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: p.client.post(url, headers=alice, json={'decision': 'confirmed'}), range(2)))
    assert all(response.status_code == 200 for response in results), [response.text for response in results]
    assert results[0].json() == results[1].json()
    assert p.client.post(url, headers=alice, json={'decision': 'needs_review'}).status_code == 409
    with Session(p.runtime) as db:
        _set_postgres_tenant(db, 'a')
        assert db.query(ServiceReceiptReadingReview).one().reviewed_by == 'alice'
        assert sum(r.payload['accion'] == 'document.reading.review' for r in db.query(EventOutbox)) == 1
        _set_postgres_tenant(db, 'b')
        assert db.query(ServiceReceiptReadingReview).count() == 0
    for sql in ("UPDATE service_receipt_reading_reviews SET decision='needs_review'", 'DELETE FROM service_receipt_reading_reviews'):
        with Session(p.runtime) as db:
            _set_postgres_tenant(db, 'a')
            with pytest.raises(DBAPIError):
                db.execute(text(sql))
    change = {'operation_id': str(uuid.uuid4()), 'expected_version': 1}
    assert send(p, change, url=path(suffix=f'/{body["bill_id"]}/versiones'),
                file=('fixture.pdf', sample_pdf(), 'application/pdf')).status_code == 200
    assert p.client.post(url, headers=alice, json={'decision': 'confirmed'}).status_code == 404
    new = dict(body, operation_id=change['operation_id'])
    draft = p.client.post(reading_path(new), headers=alice).json()
    assert (draft['source_version'], draft['status'], draft['reviewed_at']) == (2, 'pending_review', None)


def test_cfe_synthetic_amount_grant_with_runtime_role(pg_receipts, monkeypatch):
    from datetime import timedelta
    content = sample_pdf()
    pilot(monkeypatch, content)
    p = pg_receipts
    check_schema(p.runtime)
    body = create_fictional_draft(p, content)
    confirm_fictional_draft(p, body)
    clock = [service.now()]
    monkeypatch.setattr(service, 'now', lambda: clock[0])
    alice, bob = headers('alice', 'RESIDENTE'), headers('bob', 'RESIDENTE')
    grant = {'grant_id': str(uuid.uuid4()), 'recipient_id': 'bob'}
    created = p.client.post(issue_url(body), headers=alice, json=grant)
    assert created.status_code == 200, created.text
    clock[0] += timedelta(hours=23, minutes=59, seconds=59)
    assert p.client.post(recipient_url(grant), headers=alice).status_code == 404
    assert p.client.get(inbox_url(), headers=bob).json()[0]['status'] == 'invited'
    assert p.client.post(recipient_url(grant), headers=bob).status_code == 409
    def open_reading():
        return p.client.post(recipient_url(grant, action='abrir'), headers=bob)
    with ThreadPoolExecutor(max_workers=2) as pool:
        openings = list(pool.map(lambda _: open_reading(), range(2)))
    assert all(result.status_code == 200 for result in openings), [r.text for r in openings]
    assert openings[0].json() == openings[1].json()
    clock[0] += timedelta(minutes=9, seconds=59)
    assert p.client.post(recipient_url(grant), headers=bob).json()['amount_due'] == '262.00'
    clock[0] += timedelta(seconds=1)
    assert p.client.post(recipient_url(grant), headers=bob).status_code == 410
    with Session(p.runtime) as db:
        _set_postgres_tenant(db, 'a')
        r = db.query(ServiceReceiptAmountGrant).one()
        assert r.expires_at-r.issued_at == timedelta(hours=24)
        opening = db.query(ServiceReceiptAmountOpening).one()
        assert opening.expires_at-opening.opened_at == timedelta(minutes=10)
        audits = [e.payload for e in db.query(EventOutbox) if e.payload['entidad_id'] == grant['grant_id']]
        assert len(audits) == 4 and sum(x['resultado'] == 'denegado' for x in audits) == 1
        assert sum(x['accion'] == 'document.amount_demo.open' for x in audits) == 1
        assert '262.20' not in str(audits) and '262.00' not in str(audits)
        _set_postgres_tenant(db, 'b')
        assert db.query(ServiceReceiptAmountGrant).count() == 0
        assert db.query(ServiceReceiptAmountOpening).count() == 0
    for table in ('service_receipt_amount_grants', 'service_receipt_amount_openings'):
        for statement in (f'UPDATE {table} SET expires_at=now()', f'DELETE FROM {table}'):
            with Session(p.runtime) as db:
                _set_postgres_tenant(db, 'a')
                with pytest.raises(DBAPIError):
                    db.execute(text(statement))


def test_simultaneous_same_intent_recovers_one_version(pg_receipts):
    p=pg_receipts
    p.store.barrier=threading.Barrier(2)
    body=command()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:send(p,body),range(2)))
    assert [r.status_code for r in results]==[200,200], [r.text for r in results]
    assert results[0].json()==results[1].json()
    with Session(p.runtime) as db:
        _set_postgres_tenant(db,'a')
        assert db.query(ServiceDocumentVersion).count()==db.query(ServiceUpload).count()==1
        assert db.query(EventOutbox).count()==2


def test_external_scope_revocation_during_download_blocks_bytes(pg_receipts):
    p=pg_receipts
    body=command()
    assert send(p,body).status_code==200
    def revoke():
        with Session(p.owner) as db:
            db.get(UserTenantScope,p.scopes['alice']).estado=ScopeStatus.REVOCADO
            db.commit()
    p.store.read_hook=revoke
    response=p.client.get(path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo'),headers=headers('alice','RESIDENTE'))
    assert response.status_code==404 and not response.headers['content-type'].startswith('application/pdf')


def test_column_privileges_and_state_guards_preserve_history(pg_receipts):
    p=pg_receipts
    body=command()
    assert send(p,body).status_code==200
    for sql in ["UPDATE service_bills SET amount=0", "UPDATE service_uploads SET blob_key='other'",
                "DELETE FROM service_document_versions", "UPDATE service_uploads SET state='cleanup_pending'",
                "UPDATE service_bills SET current_version=3"]:
        with Session(p.runtime) as db:
            _set_postgres_tenant(db,'a')
            with pytest.raises(DBAPIError):
                db.execute(text(sql))
                db.commit()
    with Session(p.runtime) as db:
        _set_postgres_tenant(db,'a')
        db.execute(text("UPDATE housing_relationships SET revoked_at=now(),version=version+1 WHERE relationship_id='rel_alice'"))
        db.commit()
        with pytest.raises(DBAPIError):
            db.execute(text("UPDATE housing_relationships SET revoked_at=NULL,version=version+1 WHERE relationship_id='rel_alice'"))
            db.commit()


def test_real_outbox_failure_rolls_back_final_attachment(pg_receipts):
    p=pg_receipts
    with p.owner.begin() as conn:
        conn.exec_driver_sql(f"""CREATE FUNCTION {p.schema}.reject_registration() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.payload->>'accion'='bill.register' THEN RAISE EXCEPTION 'synthetic failure'; END IF; RETURN NEW; END $$;
            CREATE TRIGGER reject_registration BEFORE INSERT ON {p.schema}.event_outbox
            FOR EACH ROW EXECUTE FUNCTION {p.schema}.reject_registration();""",execution_options={'no_parameters':True})
    body=command()
    assert send(p,body).status_code==503
    with Session(p.runtime) as db:
        _set_postgres_tenant(db,'a')
        assert db.query(ServiceBill).count()==db.query(ServiceDocumentVersion).count()==0
        assert db.query(ServiceUpload).one().state=='staged'
    with p.owner.begin() as conn:
        conn.execute(text(f'DROP TRIGGER reject_registration ON {p.schema}.event_outbox'))
    assert send(p,body).status_code==200


def test_runtime_rejects_cross_tenant_object_links(pg_receipts):
    p=pg_receipts
    body=command()
    assert send(p,body).status_code==200
    with Session(p.runtime) as db:
        _set_postgres_tenant(db,'b')
        with pytest.raises(DBAPIError):
            db.add(ServiceBill(bill_id=str(uuid.uuid4()),condominio_id='b',account_id='alice_private',
                reference='cross',period_start=body['period_start'],period_end=body['period_end'],
                issued_on=body['issued_on'],due_on=body['due_on'],amount=1,currency='MXN',current_version=1,created_by='alice'))
            db.commit()


def test_browser_to_api_to_postgres_complete_story(pg_receipts,tmp_path,monkeypatch):
    """Real loopback HTTP + Chromium; Clerk identity provider is a local stub."""
    if os.getenv('AXS_SERVICES_BROWSER_TEST')!='1':
        pytest.skip('Browser story runs in the dedicated services CI job')
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    monkeypatch.setenv('AXS_SERVICES_CFE_REVIEW_ENABLED', 'true')
    import base64
    import socket
    import subprocess
    import time
    import uvicorn
    from fastapi.responses import HTMLResponse
    from backend.core.auth.jwt import create_access_token
    p=pg_receipts
    @p.app.get('/__services_fixture_ui')
    def fixture_ui():
        return HTMLResponse('<!doctype html><html lang="es"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AXS · Ensayo sintético</title><div id="root"></div></html>')
    @p.app.post('/__services_fixture_revoke')
    def fixture_revoke():
        with Session(p.owner) as db:
            _set_postgres_tenant(db,'a')
            row=db.get(HousingRelationship,'rel_alice')
            row.revoked_at=p.now
            row.version+=1
            db.commit()
        return {'revoked':True}
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(p.app,log_level='error',access_log=False))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    try:
        deadline=time.monotonic()+10
        while not server.started and time.monotonic()<deadline:
            time.sleep(0.05)
        assert server.started
        env={**os.environ,'AXS_SERVICES_BROWSER_BASE':f'http://127.0.0.1:{port}',
            'AXS_SERVICES_BROWSER_ALICE_TOKEN':create_access_token('alice','RESIDENTE'),
            'AXS_SERVICES_BROWSER_ADMIN_TOKEN':create_access_token('admin','ADMIN_CONDOMINIO'),
            'AXS_SERVICES_BROWSER_PDF':base64.b64encode(sample_pdf()).decode(),
            'AXS_SERVICES_SCREENSHOTS':str(tmp_path/'screenshots')}
        result=subprocess.run(['node','tests/services-receipts.browser.cjs'],cwd=Path(__file__).parents[2]/'frontend-next',
                              env=env,capture_output=True,text=True,timeout=180)
        assert result.returncode==0,result.stdout+'\n'+result.stderr
        print(result.stdout)
        # This checks durable state reached through the UI, not a mocked fetch.
        with Session(p.runtime) as db:
            _set_postgres_tenant(db,'a')
            assert db.query(ServiceBill).count()==1
            assert db.query(ServiceDocumentVersion).count()==2
            assert db.query(ServiceUpload).filter_by(state='attached').count()==2
            assert [(r.source_version,r.decision) for r in db.query(ServiceReceiptReadingReview)
                    .order_by(ServiceReceiptReadingReview.source_version)]==[(1,'confirmed'),(2,'needs_review')]
            assert db.query(EventOutbox).filter(EventOutbox.payload.isnot(None)).count()>5
        destination=os.getenv('AXS_SERVICES_BROWSER_ARTIFACT_DIR')
        if destination:
            import shutil
            shutil.copytree(tmp_path/'screenshots',destination,dirs_exist_ok=True)
    finally:
        server.should_exit=True
        thread.join(timeout=10)
        sock.close()
