"""Real HTTP/session → service ACL → metadata/outbox → private store contract."""
from datetime import timedelta
import hashlib
import io
import json
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import text

from backend.core.security_denial import SecurityDenial
from backend.core.services_upload_limit import MAX_BODY, ServicesUploadLimit
from backend.db.core import EventOutbox, ScopeStatus, UserTenantScope, get_core_db
from backend.db.core.service_models import HousingRelationship
from backend.db.core.service_document_models import ServiceBill, ServiceDocumentVersion, ServiceStorageLimit, ServiceUpload
from backend.db.gov import Authority, AuthorityType, GovStatus, Policy, PolicyScope, get_gov_db
from backend.routers.services_router import router
from backend.services import service_receipts as service
from backend.services.service_files import MAX_BYTES, PrivateServiceStore
from tests.test_service_access import seed_service_data
from tests.test_reglas_acceso import headers


def pdf(active=False):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    if active:
        writer.add_js("app.alert('blocked')")
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def image(fmt='PNG'):
    result = io.BytesIO()
    Image.new('RGB', (100, 100), 'blue').save(result, format=fmt)
    return result.getvalue()


def application(db, gov):
    app = FastAPI()
    app.include_router(router)
    app.add_middleware(ServicesUploadLimit)
    def core():
        try:
            yield db
        finally:
            db.rollback()
    app.dependency_overrides[get_core_db] = core
    app.dependency_overrides[get_gov_db] = lambda: gov
    @app.exception_handler(SecurityDenial)
    async def denied(request, error):
        return JSONResponse({'detail': error.detail}, status_code=error.status_code, headers=error.headers)
    return app


def enable_controls(gov, now):
    for tenant in ('a', 'b'):
        for action in ('service.create', 'relationship.validate', 'document.cleanup'):
            gov.add(Policy(policy_id=f'{tenant}:{action}', nombre='Synthetic service command',
                ambito=PolicyScope.TENANT, target_tenant_id=tenant, accion_objetivo=action,
                limites={'services_enabled': True, 'version': 1}, estado=GovStatus.ACTIVO,
                valida_desde=(now-timedelta(days=1)).replace(tzinfo=None)))
    gov.add(Authority(authority_id='services_validator_a', identity_id='admin', tipo=AuthorityType.FIRST_TIER,
                      tenant_id='a', estado=GovStatus.ACTIVO))
    gov.commit()


def enable_storage_limits(db):
    from backend.core.tenant.context import _set_postgres_tenant
    for tenant in ('a', 'b'):
        _set_postgres_tenant(db, tenant)
        db.add(ServiceStorageLimit(condominio_id=tenant, max_bytes=100*1024*1024, max_files=100))
        db.commit()
    _set_postgres_tenant(db, 'a')


@pytest.mark.parametrize('audit_available,status', [(True, 401), (False, 503)])
def test_early_session_denial_is_private(monkeypatch, audit_available, status):
    from backend.core.aup_runtime_blocks import AUPSessionGuard
    async def conserve(self, request, reason):
        return audit_available
    monkeypatch.setattr(AUPSessionGuard, '_conservar_rechazo', conserve)
    app = FastAPI()
    @app.get('/servicios/contextos')
    def unreachable():
        pytest.fail('Missing session must be denied before the route')
    app.add_middleware(AUPSessionGuard)
    app.add_middleware(ServicesUploadLimit)
    with TestClient(app) as client:
        response = client.get('/servicios/contextos')
    assert response.status_code == status
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'


@pytest.fixture
def receipts(db_core_session, db_gov_session, monkeypatch):
    db_core_session.execute(text('PRAGMA foreign_keys=ON'))
    data = seed_service_data(db_core_session, db_gov_session)
    enable_controls(db_gov_session, data.now)
    enable_storage_limits(data.db)
    class Store:
        assets = {}
        puts = 0
        reads = 0
        fail = False
        put_hook = None
        read_hook = None
        def put(self, key, content, mime):
            assert not data.db.in_transaction(), 'Provider I/O must not retain a database transaction'
            Store.puts += 1
            if Store.put_hook:
                Store.put_hook()
            if Store.fail:
                raise ConnectionError('private provider details')
            if key in Store.assets:
                raise RuntimeError('already stored')
            Store.assets[key] = content
        def read(self, key):
            assert not data.db.in_transaction()
            Store.reads += 1
            if Store.read_hook:
                Store.read_hook()
            return Store.assets[key]
        def delete(self, key):
            assert not data.db.in_transaction()
            Store.assets.pop(key, None)
    monkeypatch.setattr(service, 'PrivateServiceStore', Store)
    with TestClient(application(data.db, data.gov)) as client:
        data.client, data.store = client, Store
        yield data


def path(account='alice_private', tenant='a', suffix='', relationship='rel_alice', admin=None):
    query = f'relationship={relationship}' if relationship else f'admin_scope_id={admin}' if admin else ''
    return f'/servicios/{tenant}/expedientes/{account}/recibos{suffix}?{query}'


def command(**changes):
    return {'operation_id': str(uuid.uuid4()), 'bill_id': str(uuid.uuid4()), 'reference': 'Synthetic water bill',
        'period_start': '2026-11-01', 'period_end': '2026-11-30', 'issued_on': '2026-11-25',
        'due_on': '2026-12-05', 'amount': '1234.50', 'currency': 'MXN', **changes}


def send(data, payload=None, *, file=None, url=None, user='alice'):
    return data.client.post(url or path(), headers=headers(user, 'RESIDENTE'),
        data={'metadata': json.dumps(payload or command())}, files={'archivo': file or ('bill.pdf', pdf(), 'application/pdf')})


def test_full_receipt_retry_download_and_audit(receipts):
    data = receipts
    body = command()
    first = send(data, body)
    assert first.status_code == 200, first.text
    assert first.json()['version'] == 1
    assert 'no-store' in first.headers['cache-control']
    assert 'blob_key' not in first.text and 'vercel' not in first.text
    assert send(data, body).json() == first.json()
    assert data.store.puts == 1
    assert data.db.query(ServiceBill).count() == data.db.query(ServiceDocumentVersion).count() == 1
    assert data.db.query(EventOutbox).count() == 2
    versions = data.client.get(path(suffix=f'/{body["bill_id"]}/versiones'), headers=headers('alice','RESIDENTE'))
    assert versions.json()[0]['status'] == 'vigente'
    url = path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo')
    response = data.client.get(url, headers=headers('alice','RESIDENTE'))
    assert response.content == pdf() and response.headers['content-type'] == 'application/pdf'
    assert response.headers['content-disposition'].startswith('attachment;')
    assert 'no-store' in response.headers['cache-control']
    events = data.db.query(EventOutbox).all()
    assert events[-1].payload['accion'] == 'document.read'
    assert body['reference'] not in str([e.payload for e in events])
    assert '1234.50' not in str([e.payload for e in events])


def test_version_replacement_preserves_original_and_stale_writes_conflict(receipts):
    body = command()
    assert send(receipts, body).status_code == 200
    version = {'operation_id': str(uuid.uuid4()), 'expected_version': 1}
    url = path(suffix=f'/{body["bill_id"]}/versiones')
    response = send(receipts, version, url=url, file=('bill.png', image(), 'image/png'))
    assert response.status_code == 200, response.text
    assert response.json()['version'] == 2
    assert send(receipts, version, url=url, file=('bill.png', image(), 'image/png')).json() == response.json()
    assert send(receipts, {**version, 'operation_id': str(uuid.uuid4())}, url=url).status_code == 409
    rows = receipts.client.get(url, headers=headers('alice','RESIDENTE')).json()
    assert [r['status'] for r in rows] == ['vigente','sustituida']
    original = receipts.client.get(path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo'), headers=headers('alice','RESIDENTE'))
    assert original.content == pdf()
    assert receipts.db.query(ServiceUpload).count() == 2


@pytest.mark.parametrize('user,rel', [('bob','rel_bob'),('owner','rel_owner'),('guard',None),('msp',None),('admin',None)])
def test_other_person_or_role_never_reaches_private_store(receipts, user, rel):
    response = send(receipts, user=user, url=path(relationship=rel))
    assert response.status_code == 404
    assert receipts.store.puts == receipts.store.reads == 0
    assert receipts.db.query(ServiceUpload).count() == 0


def test_cross_tenant_and_parent_binding_before_storage(receipts):
    body = command()
    assert send(receipts, body).status_code == 200
    for url in [path(tenant='b', relationship='rel_b'), path(account='bob_private', relationship='rel_bob')]:
        assert send(receipts, body, url=url).status_code == 404
    reads = receipts.store.reads
    wrong = path(account='private_b', tenant='b', relationship='rel_b', suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo')
    assert receipts.client.get(wrong, headers=headers('alice','RESIDENTE')).status_code == 404
    assert receipts.store.reads == reads


@pytest.mark.parametrize('file,status', [
    (('bill.pdf', b'<html>active</html>', 'application/pdf'),422),
    (('bill.pdf', pdf(True), 'application/pdf'),422),
    (('bill.svg', b'<svg/>', 'image/svg+xml'),422),
    (('bill.jpg', image(), 'image/jpeg'),422),
    (('bill.pdf', pdf(), 'text/html'),422),
    (('bill.png', b'x'*(MAX_BYTES+1), 'image/png'),413),
])
def test_file_validation_precedes_storage(receipts,file,status):
    result = send(receipts,file=file)
    assert result.status_code == status, result.text
    assert receipts.store.puts == 0
    assert receipts.db.query(ServiceUpload).count() == 0


@pytest.mark.parametrize('format,mime,ext', [('JPEG','image/jpeg','jpg'),('PNG','image/png','png')])
def test_images_are_normalized_and_hash_verified(receipts,format,mime,ext):
    response = send(receipts,file=(f'bill.{ext}',image(format),mime))
    assert response.status_code == 200, response.text
    stored = next(iter(receipts.store.assets.values()))
    assert hashlib.sha256(stored).hexdigest() == response.json()['sha256']


def test_failed_provider_keeps_durable_unattached_intent_and_retry_recovers(receipts):
    receipts.store.fail = True
    body = command()
    result = send(receipts,body)
    assert result.status_code == 503
    assert 'private provider' not in result.text
    assert receipts.db.query(ServiceBill).count() == 0
    assert receipts.db.query(ServiceUpload).one().state == 'staged'
    receipts.store.fail = False
    assert send(receipts,body).status_code == 200
    assert receipts.db.query(ServiceUpload).count() == 1


def test_lost_commit_response_recovers_same_operation(receipts,monkeypatch):
    real = receipts.db.commit
    calls = []
    def ambiguous():
        real()
        calls.append(1)
        if len(calls) == 2:
            raise ConnectionError('response lost after committed transaction')
    monkeypatch.setattr(receipts.db,'commit',ambiguous)
    body = command()
    assert send(receipts,body).status_code == 503
    assert send(receipts,body).status_code == 200
    assert receipts.db.query(ServiceDocumentVersion).count() == 1
    assert receipts.store.puts == 1


def test_audit_failure_prevents_business_success_but_preserves_intent(receipts,monkeypatch):
    real = service.audit
    def failed(db, actor_audit, ctx, identity, action, **metadata):
        if action == 'bill.register':
            raise RuntimeError('audit unavailable')
        return real(db,actor_audit,ctx,identity,action,**metadata)
    monkeypatch.setattr(service,'audit',failed)
    body = command()
    assert send(receipts,body).status_code == 503
    assert receipts.db.query(ServiceBill).count() == receipts.db.query(ServiceDocumentVersion).count() == 0
    assert receipts.db.query(ServiceUpload).one().state == 'staged'
    assert receipts.db.query(EventOutbox).count() == 1
    monkeypatch.setattr(service,'audit',real)
    assert send(receipts,body).status_code == 200
    assert receipts.db.query(ServiceDocumentVersion).count() == 1


@pytest.mark.parametrize('phase',['put','read'])
def test_revocation_during_provider_io_prevents_delivery_or_attachment(receipts,phase):
    body = command()
    def revoke():
        receipts.db.get(HousingRelationship,'rel_alice').revoked_at = receipts.now
        receipts.db.commit()
    if phase == 'put':
        receipts.store.put_hook = revoke
        assert send(receipts,body).status_code == 404
        assert receipts.db.query(ServiceBill).count() == 0
    else:
        assert send(receipts,body).status_code == 200
        receipts.store.read_hook = revoke
        result = receipts.client.get(path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo'), headers=headers('alice','RESIDENTE'))
        assert result.status_code == 404 and not result.headers['content-type'].startswith('application/pdf')
        assert receipts.db.query(EventOutbox).count() == 2


def test_corrupt_provider_bytes_never_delivered(receipts):
    body = command()
    assert send(receipts,body).status_code == 200
    key = next(iter(receipts.store.assets))
    receipts.store.assets[key] = b'corrupted'
    result = receipts.client.get(path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo'), headers=headers('alice','RESIDENTE'))
    assert result.status_code == 503 and b'corrupted' not in result.content


def test_schema_owned_fields_and_bad_metadata_rejected(receipts):
    assert send(receipts,command(created_by='admin')).status_code == 422
    assert send(receipts,command(period_end='2026-01-01')).status_code == 422
    assert send(receipts,command(amount='1.001')).status_code == 422
    assert send(receipts,command(currency='EUR')).status_code == 422
    assert receipts.store.puts == 0


def test_governed_relationship_and_create_account_flow(receipts):
    client = receipts.client
    ctx = client.get('/servicios/contextos',headers=headers('admin','ADMIN_CONDOMINIO')).json()[0]
    query = f'?admin_scope_id={ctx["admin_scope_id"]}'
    payload = {'relationship_id':str(uuid.uuid4()),'usuario_id':'bob','casa_id':'home_a',
               'kind':'propietario','source_ref':'Synthetic validated declaration'}
    url = '/servicios/a/relaciones'+query
    assert client.post(url,json=payload,headers=headers('bob','ADMIN_CONDOMINIO')).status_code == 403
    first = client.post(url,json=payload,headers=headers('admin','ADMIN_CONDOMINIO'))
    assert first.status_code == 200, first.text
    assert client.post(url,json=payload,headers=headers('admin','ADMIN_CONDOMINIO')).json() == first.json()
    account = {'account_id':str(uuid.uuid4()),'alias':'Private electricity'}
    account_url = f'/servicios/a/expedientes?relationship={payload["relationship_id"]}'
    result = client.post(account_url,json=account,headers=headers('bob','RESIDENTE'))
    assert result.status_code == 200, result.text
    assert client.post(account_url,json=account,headers=headers('bob','RESIDENTE')).json() == result.json()
    assert client.get('/servicios/a/expedientes'+query,headers=headers('admin','ADMIN_CONDOMINIO')).json() == [
        {'account_id':'common_a','alias':'Common water','scope':'comun','actions':['bill.register','document.upload','document.read']}]
    revoked = client.post(f'/servicios/a/relaciones/{payload["relationship_id"]}/revocar'+query,
        json={'expected_version':1},headers=headers('admin','ADMIN_CONDOMINIO'))
    assert revoked.status_code == 200 and revoked.json()['version'] == 2
    assert client.get(account_url,headers=headers('bob','RESIDENTE')).status_code == 403


def test_scope_required_for_contexts_and_common_documents(receipts):
    assert receipts.client.get('/servicios/contextos',headers=headers('guard','GUARDIA')).json() == []
    query = f'?admin_scope_id={receipts.scopes["admin"]}'
    account = receipts.client.post('/servicios/a/expedientes'+query,json={'account_id':str(uuid.uuid4()),'alias':'Common electricity'},headers=headers('admin','ADMIN_CONDOMINIO'))
    assert account.status_code == 200
    common = send(receipts, user='admin', url=path(account=account.json()['account_id'],relationship=None,admin=receipts.scopes['admin']))
    assert common.status_code == 200, common.text
    assert receipts.client.get('/servicios/a/relaciones'+query,headers=headers('guard','ADMIN_CONDOMINIO')).status_code == 403


def test_cleanup_selects_only_old_unattached_objects(receipts):
    body = command()
    receipts.store.fail = True
    assert send(receipts,body).status_code == 503
    receipts.store.fail = False
    pending = receipts.db.query(ServiceUpload).one()
    pending.created_at = receipts.now-timedelta(hours=2)
    receipts.db.commit()
    valid = command()
    assert send(receipts,valid).status_code == 200
    url = f'/servicios/a/mantenimiento/cargas-huerfanas?admin_scope_id={receipts.scopes["admin"]}'
    result = receipts.client.post(url,headers=headers('admin','ADMIN_CONDOMINIO'))
    assert result.status_code == 200 and result.json() == {'cleaned':1}
    assert receipts.db.get(ServiceUpload,body['operation_id']).state == 'deleted'
    assert receipts.db.get(ServiceUpload,valid['operation_id']).state == 'attached'
    assert send(receipts,body).status_code == 409


def test_body_limit_before_form_spooling(receipts):
    response = receipts.client.post(path(),headers={**headers('alice','RESIDENTE'),'Content-Length':str(MAX_BODY+1)},content=b'')
    assert response.status_code == 413
    assert receipts.store.puts == 0


def test_private_blob_adapter_has_no_public_or_overwrite_path(monkeypatch):
    from types import SimpleNamespace
    from vercel import blob
    monkeypatch.setenv('BLOB_READ_WRITE_TOKEN','synthetic-services-token')
    calls={}
    def put(key,content,**options):
        calls['put']=options
        return SimpleNamespace(pathname=key,url=f'https://synthetic.private.blob.vercel-storage.com/{key}')
    def get(key,**options):
        calls['get']=options
        return SimpleNamespace(status_code=200,content=b'bytes')
    monkeypatch.setattr(blob,'put',put)
    monkeypatch.setattr(blob,'get',get)
    adapter=PrivateServiceStore()
    adapter.put('axs-servicios/test',b'bytes','application/pdf')
    assert adapter.read('axs-servicios/test') == b'bytes'
    assert calls['put']['access'] == calls['get']['access'] == 'private'
    assert calls['put']['overwrite'] is False and calls['get']['use_cache'] is False


def test_tenant_quota_is_reserved_and_cannot_be_set_by_client(receipts):
    quota = receipts.db.get(ServiceStorageLimit,'a')
    quota.max_files = 1
    receipts.db.commit()
    assert send(receipts).status_code == 200
    assert send(receipts).status_code == 409
    assert receipts.store.puts == 1


def test_missing_storage_limit_blocks_provider_io(receipts):
    receipts.db.delete(receipts.db.get(ServiceStorageLimit,'a'))
    receipts.db.commit()
    assert send(receipts).status_code == 503
    assert receipts.store.puts == 0


def test_hash_warning_is_limited_to_the_authorized_account(receipts):
    first = send(receipts)
    second = send(receipts)
    assert first.status_code == second.status_code == 200
    assert first.json()['duplicate_in_account'] is False
    assert second.json()['duplicate_in_account'] is True
    other = send(receipts,url=path(account='bob_private',relationship='rel_bob'),user='bob')
    assert other.status_code == 200
    assert other.json()['duplicate_in_account'] is False


def test_relationship_validator_cannot_clean_without_cleanup_policy(receipts):
    receipts.gov.get(Policy,'a:document.cleanup').estado=GovStatus.REVOCADO
    receipts.gov.commit()
    url=f'/servicios/a/mantenimiento/cargas-huerfanas?admin_scope_id={receipts.scopes["admin"]}'
    assert receipts.client.post(url,headers=headers('admin','ADMIN_CONDOMINIO')).status_code==403


def test_retry_cannot_change_the_declared_purpose(receipts):
    body=command()
    assert send(receipts,body).status_code==200
    assert send(receipts,body,url=path()+'&purpose=otra_finalidad').status_code==409
    assert receipts.store.puts==1
