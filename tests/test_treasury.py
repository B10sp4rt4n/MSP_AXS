"""Real FastAPI/auth/SQLAlchemy paths, synthetic data and a private-store double."""
from datetime import timedelta
import copy
import hashlib
import io
import json
from types import SimpleNamespace
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import func
from backend.core.security_denial import SecurityDenial
from backend.core.services_upload_limit import ServicesUploadLimit
from backend.db.core import AccessLevel, EventOutbox, MSPMembership, ScopeStatus, UserTenantScope, Usuario, get_core_db
from backend.db.gov import GovStatus, Policy, PolicyScope, get_gov_db
from backend.routers.treasury_router import router
from backend.treasury import service
from backend.treasury.access import Context, authorize
from backend.treasury.calculations import calculate_month, snapshot, totals
from backend.treasury.inputs import ReportInput
from backend.treasury.models import TreasuryAccess, TreasuryDocument, TreasuryReport, TreasuryReview, TreasurySettings
from tests.test_service_access import seed_service_data
from tests.test_service_receipts import pdf
from tests.test_reglas_acceso import headers


def metadata():
    return {'report_id':str(uuid.uuid4()),'title':'Reporte ficticio de conciliación','period_start':'2026-01-01','period_end':'2026-02-28',
        'reference_casa_id':None,'currency':None,'months':[
        dict(id='2026-01',label='Enero',opening=0,maintenance=100000,regularizations=0,extraordinary=0,expenses=80000,yearEndFund=1000,gardenFund=0,reportedFunds=80000,reportedIncome=100000,reportedClosing=19000),
        dict(id='2026-02',label='Febrero',opening=19000,maintenance=10000,regularizations=0,extraordinary=0,expenses=40000,yearEndFund=0,gardenFund=0,reportedFunds=0,reportedIncome=29000,reportedClosing=-11000)],
        'extra_observations':[dict(case_id='obra',title='Identificar una obra de prueba',category='Clasificación',period='Enero',finding='El reporte ficticio incluye una obra sin un desglose individual.',action='Solicitar el desglose de la obra y los documentos de respaldo.',requires_support=True)]}


@pytest.fixture
def treasury(db_core_session,db_gov_session,monkeypatch):
    seed=seed_service_data(db_core_session,db_gov_session);db=seed.db;gov=seed.gov
    for tenant in ('a','b'):
        db.add(TreasurySettings(condominio_id=tenant,enabled=True,release_stage='piloto',timezone_name='America/Mexico_City',version=1))
        for action in ('treasury.read','treasury.import','treasury.review','treasury.upload'):
            gov.add(Policy(policy_id=tenant+':'+action,nombre='Política ficticia de Tesorería',ambito=PolicyScope.TENANT,
                target_tenant_id=tenant,accion_objetivo=action,limites={'treasury_enabled':True,'version':1},estado=GovStatus.ACTIVO,
                valida_desde=(seed.now-timedelta(days=1)).replace(tzinfo=None)))
    db.add(Usuario(usuario_id='viewer',email='viewer@treasury.invalid',rol='ADMIN_CONDOMINIO',condominio_id='a'))
    db.flush()
    other=UserTenantScope(usuario_id='admin',tenant_id='b',access_level=AccessLevel.ADMIN_CONDOMINIO,estado=ScopeStatus.ACTIVO)
    viewer=UserTenantScope(usuario_id='viewer',tenant_id='a',access_level=AccessLevel.ADMIN_CONDOMINIO,estado=ScopeStatus.ACTIVO)
    db.add_all([other,viewer]);db.flush()
    for access_id,tenant,user,scope,role in [('access-a','a','admin',seed.scopes['admin'],'conciliador'),('access-b','b','admin',other.id,'consulta'),('access-view','a','viewer',viewer.id,'consulta')]:
        db.add(TreasuryAccess(access_id=access_id,condominio_id=tenant,usuario_id=user,role=role,origin_scope_id=scope,source_ref='synthetic-request',valid_from=seed.now-timedelta(days=1)))
    db.commit();gov.commit()
    class Store:
        assets={};fail_put=False;read_hook=None
        def put(self,key,data,mime):
            if Store.fail_put:raise RuntimeError('Synthetic store failure')
            if key in Store.assets:raise RuntimeError('Already stored')
            Store.assets[key]=data
        def read(self,key):
            if Store.read_hook:Store.read_hook()
            if key not in Store.assets:raise HTTPException(503,'not found')
            return Store.assets[key]
    monkeypatch.setattr(service,'PrivateServiceStore',Store)
    app=FastAPI();app.include_router(router);app.add_middleware(ServicesUploadLimit)
    def core():
        try:yield db
        finally:db.rollback()
    app.dependency_overrides[get_core_db]=core;app.dependency_overrides[get_gov_db]=lambda:gov
    @app.exception_handler(SecurityDenial)
    async def denial(request,error):return JSONResponse({'detail':error.detail},status_code=error.status_code,headers=error.headers)
    client=TestClient(app)
    with client:yield SimpleNamespace(db=db,gov=gov,seed=seed,client=client,store=Store)


def base(tenant='a',access='access-a'):
    return f'/tesoreria/{tenant}/reportes?access_id={access}'


def report_path(body,tenant='a',access='access-a'):
    return f'/tesoreria/{tenant}/reportes/{body["report_id"]}?access_id={access}'


def upload_report(t,body=None,tenant='a',access='access-a',user='admin',data=None):
    body=body or metadata()
    response=t.client.post(base(tenant,access),headers=headers(user,'ADMIN_CONDOMINIO' if user in ('admin','viewer') else 'RESIDENTE'),data={'metadata':json.dumps(body)},files={'archivo':('synthetic.pdf',data or pdf(),'application/pdf')})
    return body,response


def read(t,body,tenant='a',access='access-a',user='admin'):
    return t.client.get(report_path(body,tenant,access),headers=headers(user,'ADMIN_CONDOMINIO' if user in ('admin','viewer') else 'RESIDENTE'))


def review(t,body,case='ingresos',**changes):
    value=dict(review_id=str(uuid.uuid4()),base_version=0,status='en_revision',note='Se solicita una aclaración documentada.',method='pdf_fuente',document_ids=[])
    value.update(changes)
    path=f'/tesoreria/a/reportes/{body["report_id"]}/observaciones/{case}/aclaraciones?access_id=access-a'
    return t.client.post(path,headers=headers('admin','ADMIN_CONDOMINIO'),json=value)


def support(t,body,case='saldo',document_id=None):
    from pypdf import PdfWriter
    writer=PdfWriter();writer.add_blank_page(width=120,height=120);stream=io.BytesIO();writer.write(stream)
    path=f'/tesoreria/a/reportes/{body["report_id"]}/observaciones/{case}/documentos?access_id=access-a'
    id=document_id or str(uuid.uuid4())
    return id,t.client.post(path,headers=headers('admin','ADMIN_CONDOMINIO'),data={'document_id':id},files={'archivo':('support.pdf',stream.getvalue(),'application/pdf')})


def test_generic_integer_calculations_and_observations():
    body=ReportInput.model_validate(metadata());value=snapshot(body)
    assert calculate_month(value['months'][0])['funds_difference']==79000
    assert calculate_month(value['months'][1])['closing']==-11000
    assert totals(value['months'])==dict(income=110000,expenses=120000,funds=1000,closing=-11000)
    assert {o['case_id'] for o in value['observations']}=={'ingresos','resultado','fondos-2026-01','saldo','cuotas','obra'}


def test_deployment_audit_reaches_event_and_legacy_retry_is_idempotent(treasury,db_event_engine):
    from sqlalchemy.orm import sessionmaker
    from backend.db.event import Event
    from backend.services.event_outbox import publicar_evento
    t=treasury
    service.audit(t.db,{'identity_id':'admin','session_hash':'synthetic-deployment-hash',
        'origin':'deployment_import','motivo':'Importación ficticia'},Context('a','access-a'),
        'synthetic-report','treasury.report.import',months=2,observations=6)
    t.db.commit()
    row=t.db.query(EventOutbox).one()
    original=copy.deepcopy(row.payload)
    assert 'origin' not in original
    assert original['metadata_json']['origin']=='deployment_import'
    legacy={**original,'origin':'deployment_import'}
    factory=sessionmaker(bind=db_event_engine)
    with factory() as event_db:
        publicar_evento(event_db,legacy)
        publicar_evento(event_db,original)
        event=event_db.query(Event).one()
        assert event.hash_evento==original['hash_evento']
        assert event.metadata_json==original['metadata_json']
        assert event.event_uid==row.event_uid
    assert row.payload==original and legacy['origin']=='deployment_import'
    with factory() as event_db,pytest.raises(ValueError):
        publicar_evento(event_db,{**legacy,'origin':'unrecognized'})
    with factory() as event_db,pytest.raises(ValueError):
        publicar_evento(event_db,{**legacy,'metadata_json':{'origin':'portal'}})


@pytest.mark.parametrize('mutation',[lambda x:x['months'].append(x['months'][0]),lambda x:x['months'][0].update(maintenance=1.5),lambda x:x['months'][0].update(expenses=-1),lambda x:x.update(reference_casa_id='home_a')])
def test_transcription_rejects_duplicates_floats_and_invalid_signs(mutation):
    value=metadata();mutation(value)
    with pytest.raises(ValueError):ReportInput.model_validate(value)


def test_source_import_private_snapshot_and_idempotency(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200,response.text
    result=read(t,body);assert result.status_code==200,result.text
    data=result.json();assert len(data['months'])==2 and len(data['observations'])==6
    assert data['scope']=='comun' and data['reference_unit'] is None and data['reference_casa_id'] is None and data['currency'] is None
    assert data['documents'][0]['kind']=='source' and 'blob_key' not in str(data)
    assert upload_report(t,body)[1].status_code==200
    assert t.db.query(TreasuryReport).count()==1 and t.db.query(TreasuryDocument).count()==1
    changed=copy.deepcopy(body);changed['title']='Otro reporte con el mismo identificador'
    assert upload_report(t,changed)[1].status_code==409
    assert upload_report(t,metadata())[1].status_code==409


@pytest.mark.parametrize('user',['alice','bob','owner','guard','msp','committee'])
def test_same_house_and_global_roles_do_not_grant_treasury(treasury,user):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    assert read(t,body,user=user).status_code==404


@pytest.mark.parametrize('user',['alice','bob','owner','guard','msp','committee'])
def test_non_administrator_is_denied_even_with_explicit_financial_grant(treasury,user):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    t.db.add(TreasuryAccess(access_id='wrong-grant',condominio_id='a',usuario_id=user,role='conciliador',
        origin_scope_id=t.seed.scopes[user],source_ref='synthetic-misconfiguration',valid_from=t.seed.now-timedelta(days=1)))
    t.db.commit()
    # A claimed global administrator role does not replace the actual tenant scope.
    claimed=headers(user,'ADMIN_CONDOMINIO')
    paths=[base(access='wrong-grant'),report_path(body,access='wrong-grant'),
        f'/tesoreria/a/reportes/{body["report_id"]}/exportar?access_id=wrong-grant']
    for path in paths:
        assert t.client.get(path,headers=claimed).status_code==404
    assert t.client.get('/tesoreria/contextos',headers=claimed).json()==[]
    assert upload_report(t,body,access='wrong-grant',user=user)[1].status_code==404


def test_administrator_losing_tenant_role_loses_treasury_immediately(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    t.db.get(UserTenantScope,t.seed.scopes['admin']).access_level=AccessLevel.RESIDENTE
    t.db.commit()
    assert read(t,body).status_code==404
    contexts=t.client.get('/tesoreria/contextos',headers=headers('admin','ADMIN_CONDOMINIO')).json()
    assert {c['tenant_id'] for c in contexts}=={'b'}


def test_cross_tenant_and_forged_access_are_denied(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    assert read(t,body,tenant='b',access='access-b').status_code==404
    assert read(t,body,access='access-view').status_code==404
    assert t.client.get(base('b','access-b'),headers=headers('admin','ADMIN_CONDOMINIO')).json()==[]


def test_consulta_reads_but_cannot_import_or_review(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    assert read(t,body,access='access-view',user='viewer').status_code==200
    assert upload_report(t,body,access='access-view',user='viewer')[1].status_code==404


@pytest.mark.parametrize('target',['grant','scope','module','policy'])
def test_revocation_and_disabling_are_immediate(treasury,target):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    if target=='grant':t.db.get(TreasuryAccess,'access-a').revoked_at=t.seed.now
    if target=='scope':t.db.get(UserTenantScope,t.seed.scopes['admin']).revoked_at=t.seed.now
    if target=='module':t.db.get(TreasurySettings,'a').enabled=False
    if target=='policy':t.gov.get(Policy,'a:treasury.read').estado=GovStatus.REVOCADO
    t.db.commit();t.gov.commit();assert read(t,body).status_code==404


def test_provider_membership_cannot_replace_tenant_administration(treasury):
    t=treasury;t.db.add(TreasuryAccess(access_id='provider',condominio_id='a',usuario_id='msp',role='conciliador',origin_msp_id='service_msp',source_ref='explicit-test',valid_from=t.seed.now-timedelta(days=1)));t.db.commit()
    with pytest.raises(SecurityDenial):authorize(t.db,t.gov,'msp',Context('a','provider'))
    member=MSPMembership(usuario_id='msp',msp_id='service_msp',estado='activo');t.db.add(member);t.db.commit()
    with pytest.raises(SecurityDenial):authorize(t.db,t.gov,'msp',Context('a','provider'))
    member.revoked_at=t.seed.now;t.db.commit()
    with pytest.raises(SecurityDenial):authorize(t.db,t.gov,'msp',Context('a','provider'))


def test_review_versions_preserve_history_and_reject_stale_writes(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    first=review(t,body);assert first.status_code==200,first.text
    assert review(t,body).status_code==409
    second=review(t,body,base_version=1,status='validada');assert second.status_code==200,second.text
    data=read(t,body).json();assert len(data['history'])==2 and data['reviews'][0]['version']==2
    assert data['history'][1]['note']=='Se solicita una aclaración documentada.'


def test_financial_validation_requires_selected_independent_support(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    assert review(t,body,case='saldo',status='validada').status_code==422
    id,response=support(t,body);assert response.status_code==200,response.text
    assert review(t,body,case='saldo',status='validada',method='soporte_adjunto',document_ids=[id]).status_code==200
    assert review(t,body,case='fondos-2026-01',status='validada',method='soporte_adjunto',document_ids=[id]).status_code==404


def test_pdf_source_cannot_be_its_own_support_and_pending_upload_is_retryable(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    path=f'/tesoreria/a/reportes/{body["report_id"]}/observaciones/saldo/documentos?access_id=access-a'
    same=t.client.post(path,headers=headers('admin','ADMIN_CONDOMINIO'),data={'document_id':str(uuid.uuid4())},files={'archivo':('same.pdf',pdf(),'application/pdf')})
    assert same.status_code==422
    t.store.fail_put=True;id,response=support(t,body);assert response.status_code==503
    assert not [d for d in read(t,body).json()['documents'] if d['document_id']==id]
    t.store.fail_put=False;assert support(t,body,document_id=id)[1].status_code==200
    assert t.db.query(TreasuryDocument).filter_by(document_id=id).one().state=='ready'


def test_private_file_delivery_integrity_and_current_access(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    doc=read(t,body).json()['documents'][0];path=f'/tesoreria/a/reportes/{body["report_id"]}/documentos/{doc["document_id"]}/archivo?access_id=access-a'
    downloaded=t.client.get(path,headers=headers('admin','ADMIN_CONDOMINIO'));assert downloaded.status_code==200
    assert hashlib.sha256(downloaded.content).hexdigest()==doc['sha256']
    assert downloaded.headers['cache-control']=='private, no-store' and downloaded.headers['x-content-type-options']=='nosniff'
    assert t.client.get(path,headers=headers('bob','RESIDENTE')).status_code==404
    def revoke():
        t.db.get(TreasuryAccess,'access-a').revoked_at=t.seed.now;t.db.commit()
    t.store.read_hook=revoke
    assert t.client.get(path,headers=headers('admin','ADMIN_CONDOMINIO')).status_code==404


def test_exports_are_authorized_and_audit_excludes_financial_content(treasury):
    t=treasury;body,response=upload_report(t);assert response.status_code==200
    path=f'/tesoreria/a/reportes/{body["report_id"]}/exportar?access_id=access-a'
    csv=t.client.get(path+'&formato=csv',headers=headers('admin','ADMIN_CONDOMINIO'));assert csv.status_code==200 and 'Ingresos nuevos' in csv.text
    assert t.client.get(path,headers=headers('bob','RESIDENTE')).status_code==404
    assert review(t,body,note='Nota financiera que no debe aparecer en la auditoría.').status_code==200
    payloads=json.dumps([e.payload for e in t.db.query(EventOutbox).all()],default=str)
    assert 'Nota financiera' not in payloads and 'reportedClosing' not in payloads and 'synthetic.pdf' not in payloads


def test_missing_session_and_upload_size_are_private(treasury):
    t=treasury
    response=t.client.get('/tesoreria/contextos');assert response.status_code in (401,403)
    assert response.headers['cache-control']=='private, no-store'
    response=t.client.post(base(),content=b'X',headers={'content-length':str(20*1024*1024)});assert response.status_code==413


def test_portal_contexts_require_explicit_grants_and_refresh_revocations(treasury):
    t=treasury
    response=t.client.get('/tesoreria/contextos',headers=headers('admin','ADMIN_CONDOMINIO'))
    assert response.status_code==200,response.text
    assert {(c['tenant_id'],c['id']) for c in response.json()}=={('a','access-a'),('b','access-b')}
    assert t.client.get('/tesoreria/contextos',headers=headers('bob','RESIDENTE')).json()==[]
    t.db.get(TreasuryAccess,'access-a').revoked_at=t.seed.now;t.db.commit()
    assert [c['id'] for c in t.client.get('/tesoreria/contextos',headers=headers('admin','ADMIN_CONDOMINIO')).json()]==['access-b']
