"""Private reconciliation operations with current authorization and durable uploads."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import PurePath
import uuid
from fastapi import HTTPException
from sqlalchemy import and_, func, text
from backend.core.security_denial import SecurityDenial
from backend.db.core import Casa, Condominio, MSPMembership, UserTenantScope, Usuario
from backend.services.event_outbox import encolar_evento
from backend.services.service_files import PrivateServiceStore, normalize_document
from .access import CACHE, Context, authorize, denied
from .calculations import calculate_month, snapshot, totals
from .models import TreasuryAccess, TreasuryDocument, TreasuryReport, TreasuryReview

MAX_DOCUMENTS = 100
MAX_STORAGE = 100 * 1024 * 1024


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str).encode()).hexdigest()


def lock(db, key):
    if db.get_bind().dialect.name=='postgresql':
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {'key':'treasury:'+key})


def audit(db, actor_audit, ctx, entity_id, action, **metadata):
    # Financial figures, notes, names and document bytes stay out of the ledger.
    context={key:actor_audit[key] for key in ('identity_id','session_hash','motivo') if key in actor_audit}
    encolar_evento(db,ctx.tenant_id,entity_id,{**context,'entidad':'tesoreria','accion':action},
        metadata={'access_id':ctx.access_id,'origin':actor_audit.get('origin','portal'),**metadata})


def commit(db):
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def contexts(db, gov, actor_id, actor_audit):
    candidates={row[0] for row in db.query(UserTenantScope.tenant_id).filter_by(usuario_id=actor_id).all()}
    providers=[row[0] for row in db.query(MSPMembership.msp_id).filter_by(usuario_id=actor_id,estado='activo',revoked_at=None).all()]
    if providers:
        candidates.update(row[0] for row in db.query(Condominio.condominio_id).filter(Condominio.msp_id.in_(providers)).all())
    result=[]
    from backend.core.tenant.context import _set_postgres_tenant
    for tenant in sorted(candidates):
        _set_postgres_tenant(db,tenant)
        grants=db.query(TreasuryAccess).filter_by(condominio_id=tenant,usuario_id=actor_id,revoked_at=None).all()
        for grant in grants:
            ctx=Context(tenant,grant.access_id)
            try:
                config,access,_=authorize(db,gov,actor_id,ctx)
            except SecurityDenial:
                continue
            condo=db.query(Condominio).filter_by(condominio_id=tenant).one()
            result.append({'id':grant.access_id,'tenant_id':tenant,'label':condo.nombre,'role':access.role,
                           'release_stage':config.release_stage,'timezone':config.timezone_name})
            audit(db,actor_audit,ctx,tenant,'treasury.context.read')
            commit(db)
    return result


def get_report(db,ctx,report_id,ready=True):
    report=db.query(TreasuryReport).filter_by(condominio_id=ctx.tenant_id,report_id=report_id).one_or_none()
    source=db.query(TreasuryDocument).filter_by(condominio_id=ctx.tenant_id,report_id=report_id,kind='source').one_or_none()
    if not report or (ready and (not source or source.state!='ready')):
        denied()
    return report


def report_summary(db,report):
    house=db.query(Casa).filter_by(condominio_id=report.condominio_id,casa_id=report.reference_casa_id).one_or_none() if report.reference_casa_id else None
    return {'report_id':report.report_id,'title':report.title,'period_start':report.period_start.isoformat(),
            'period_end':report.period_end.isoformat(),'currency':report.currency,
            'reference_casa_id':report.reference_casa_id,'reference_unit':house.numero if house else None,
            'created_at':report.created_at,'source_sha256':report.source_sha256}


def list_reports(db,gov,actor_id,ctx,actor_audit):
    authorize(db,gov,actor_id,ctx)
    rows=db.query(TreasuryReport).join(TreasuryDocument,and_(TreasuryDocument.condominio_id==TreasuryReport.condominio_id,
        TreasuryDocument.report_id==TreasuryReport.report_id,TreasuryDocument.kind=='source',TreasuryDocument.state=='ready')).filter(
        TreasuryReport.condominio_id==ctx.tenant_id).order_by(TreasuryReport.period_end.desc()).limit(100).all()
    result=[report_summary(db,row) for row in rows]
    audit(db,actor_audit,ctx,ctx.tenant_id,'treasury.reports.read')
    commit(db)
    return result


def review_data(row):
    return {key:getattr(row,key) for key in ('review_id','case_id','version','status','note','method','document_ids','created_by','created_at')}


def document_data(row):
    return {key:getattr(row,key) for key in ('document_id','case_id','kind','name','mime_type','size_bytes','sha256','created_by','created_at')}


def read_report(db,gov,actor_id,ctx,report_id,actor_audit):
    authorize(db,gov,actor_id,ctx)
    report=get_report(db,ctx,report_id)
    documents=db.query(TreasuryDocument).filter_by(condominio_id=ctx.tenant_id,report_id=report_id,state='ready').order_by(TreasuryDocument.created_at).all()
    versions=db.query(TreasuryReview.case_id,func.max(TreasuryReview.version).label('latest')).filter_by(condominio_id=ctx.tenant_id,report_id=report_id).group_by(TreasuryReview.case_id).subquery()
    reviews=db.query(TreasuryReview).join(versions,and_(TreasuryReview.case_id==versions.c.case_id,TreasuryReview.version==versions.c.latest)).filter(TreasuryReview.condominio_id==ctx.tenant_id,TreasuryReview.report_id==report_id).all()
    history=db.query(TreasuryReview).filter_by(condominio_id=ctx.tenant_id,report_id=report_id).order_by(TreasuryReview.created_at.desc()).limit(101).all()
    author_ids={r.created_by for r in [*reviews,*history]}
    authors=dict(db.query(Usuario.usuario_id,Usuario.nombre).filter(Usuario.usuario_id.in_(author_ids)).all()) if author_ids else {}
    def display_review(row):
        return {**review_data(row),'actor_name':authors.get(row.created_by) or 'Persona autorizada'}
    result={**report_summary(db,report),'months':[{**row,'calculated':calculate_month(row)} for row in report.snapshot['months']],
            'totals':totals(report.snapshot['months']),'observations':report.snapshot['observations'],
            'reviews':[display_review(r) for r in reviews], 'history':[display_review(r) for r in history[:100]],
            'history_has_more':len(history)>100,'documents':[document_data(d) for d in documents]}
    audit(db,actor_audit,ctx,report_id,'treasury.report.read')
    commit(db)
    return result


def _space(db,ctx,size):
    lock(db,ctx.tenant_id+':storage')
    count,total=db.query(func.count(TreasuryDocument.document_id),func.coalesce(func.sum(TreasuryDocument.size_bytes),0)).filter_by(condominio_id=ctx.tenant_id).one()
    if count>=MAX_DOCUMENTS or total+size>MAX_STORAGE:
        raise HTTPException(413,'Se alcanzó el límite de documentos del piloto',headers=CACHE)


def finish_document(db,gov,actor_id,ctx,document_id,data,action,actor_audit):
    authorize(db,gov,actor_id,ctx,action)
    document=db.query(TreasuryDocument).populate_existing().filter_by(condominio_id=ctx.tenant_id,document_id=document_id).one()
    if document.state=='ready':
        return document_data(document)
    store=PrivateServiceStore()
    # A previous attempt can have stored bytes before its database acknowledgement.
    try:
        existing=store.read(document.blob_key)
    except Exception:
        # A missing object or transient read failure never makes a document ready.
        # put(overwrite=False) must still succeed, otherwise the intent stays pending.
        existing=None
    if existing is not None:
        if hashlib.sha256(existing).hexdigest()!=document.sha256:
            raise HTTPException(503,'No se pudo verificar el documento privado',headers=CACHE)
    else:
        store.put(document.blob_key,data,document.mime_type)
    authorize(db,gov,actor_id,ctx,action)
    document=db.query(TreasuryDocument).populate_existing().filter_by(condominio_id=ctx.tenant_id,document_id=document_id).with_for_update().one()
    if document.state=='pending':
        document.state='ready'
        audit(db,actor_audit,ctx,document.document_id,'treasury.document.ready',report_id=document.report_id,kind=document.kind)
        commit(db)
    return document_data(document)


def import_report(db,gov,actor_id,ctx,body,upload,actor_audit):
    authorize(db,gov,actor_id,ctx,'treasury.import')
    if upload.content_type!='application/pdf':
        raise HTTPException(422,'El reporte fuente debe ser un PDF estático',headers=CACHE)
    data,mime,sha=normalize_document(upload)
    try:
        value=snapshot(body)
    except ValueError:
        raise HTTPException(422,'Revisa las observaciones adicionales del reporte',headers=CACHE)
    fingerprint=digest({'metadata':body.model_dump(mode='json'),'source_sha256':sha})
    report_id=str(body.report_id)
    document_id=str(uuid.uuid5(uuid.UUID(report_id),'source'))
    lock(db,ctx.tenant_id+':import')
    report=db.query(TreasuryReport).filter_by(condominio_id=ctx.tenant_id,report_id=report_id).one_or_none()
    if report:
        if report.fingerprint!=fingerprint:
            raise HTTPException(409,'Este identificador ya corresponde a otro reporte',headers=CACHE)
    else:
        if db.query(TreasuryReport).filter_by(condominio_id=ctx.tenant_id,source_sha256=sha).first():
            raise HTTPException(409,'Este PDF ya tiene un expediente en el residencial',headers=CACHE)
        if body.reference_casa_id and not db.query(Casa).filter_by(condominio_id=ctx.tenant_id,casa_id=body.reference_casa_id).first():
            denied()
        _space(db,ctx,len(data))
        db.add(TreasuryReport(report_id=report_id,condominio_id=ctx.tenant_id,reference_casa_id=body.reference_casa_id,title=body.title,
            period_start=body.period_start,period_end=body.period_end,currency=body.currency,snapshot=value,
            fingerprint=fingerprint,source_sha256=sha,created_by=actor_id))
        db.flush()
        db.add(TreasuryDocument(document_id=document_id,condominio_id=ctx.tenant_id,report_id=report_id,case_id=None,kind='source',
            name=PurePath(upload.filename or 'reporte.pdf').name[:160],mime_type=mime,size_bytes=len(data),sha256=sha,
            blob_key=f'axs-treasury/{ctx.tenant_id}/{report_id}/{document_id}/{sha}.pdf',state='pending',created_by=actor_id))
        audit(db,actor_audit,ctx,report_id,'treasury.report.import',months=len(value['months']),observations=len(value['observations']))
        commit(db)
    finish_document(db,gov,actor_id,ctx,document_id,data,'treasury.import',actor_audit)
    return {'report_id':report_id,'document_id':document_id}


def upload_support(db,gov,actor_id,ctx,report_id,case_id,document_id,upload,actor_audit):
    authorize(db,gov,actor_id,ctx,'treasury.upload')
    report=get_report(db,ctx,report_id)
    if case_id not in {row['case_id'] for row in report.snapshot['observations']}:
        denied()
    data,mime,sha=normalize_document(upload)
    if sha==report.source_sha256:
        raise HTTPException(422,'El respaldo debe aportar evidencia adicional al PDF original',headers=CACHE)
    lock(db,ctx.tenant_id+':storage')
    document=db.query(TreasuryDocument).filter_by(condominio_id=ctx.tenant_id,document_id=document_id).one_or_none()
    if document:
        if document.report_id!=report_id or document.case_id!=case_id or document.sha256!=sha:
            raise HTTPException(409,'El identificador ya pertenece a otro documento',headers=CACHE)
    else:
        _space(db,ctx,len(data))
        extension={'application/pdf':'pdf','image/png':'png','image/jpeg':'jpg'}[mime]
        document=TreasuryDocument(document_id=document_id,condominio_id=ctx.tenant_id,report_id=report_id,case_id=case_id,kind='support',
            name=PurePath(upload.filename or 'respaldo').name[:160],mime_type=mime,size_bytes=len(data),sha256=sha,
            blob_key=f'axs-treasury/{ctx.tenant_id}/{report_id}/{document_id}/{sha}.{extension}',state='pending',created_by=actor_id)
        db.add(document)
        audit(db,actor_audit,ctx,document_id,'treasury.support.register',report_id=report_id,case_id=case_id)
        commit(db)
    return finish_document(db,gov,actor_id,ctx,document_id,data,'treasury.upload',actor_audit)


def read_document(db,gov,actor_id,ctx,report_id,document_id,actor_audit):
    authorize(db,gov,actor_id,ctx)
    get_report(db,ctx,report_id)
    document=db.query(TreasuryDocument).filter_by(condominio_id=ctx.tenant_id,report_id=report_id,document_id=document_id,state='ready').one_or_none()
    if not document:
        denied()
    data=PrivateServiceStore().read(document.blob_key)
    if hashlib.sha256(data).hexdigest()!=document.sha256 or len(data)!=document.size_bytes:
        raise HTTPException(503,'No se pudo verificar la integridad del archivo',headers=CACHE)
    authorize(db,gov,actor_id,ctx)
    result=(data,document.mime_type,document.name)
    audit(db,actor_audit,ctx,document_id,'treasury.document.read',report_id=report_id)
    commit(db)
    return result


def record_review(db,gov,actor_id,ctx,report_id,case_id,body,actor_audit):
    authorize(db,gov,actor_id,ctx,'treasury.review')
    report=get_report(db,ctx,report_id)
    observation=next((o for o in report.snapshot['observations'] if o['case_id']==case_id),None)
    if observation is None:
        denied()
    fingerprint=digest({'report_id':report_id,'case_id':case_id,**body.model_dump(mode='json')})
    lock(db,ctx.tenant_id+':'+report_id+':'+case_id)
    previous=db.query(TreasuryReview).filter_by(condominio_id=ctx.tenant_id,review_id=str(body.review_id)).one_or_none()
    if previous:
        if previous.fingerprint!=fingerprint:
            raise HTTPException(409,'Este identificador corresponde a otra aclaración',headers=CACHE)
        return review_data(previous)
    ids=[str(d) for d in body.document_ids]
    if ids:
        documents=db.query(TreasuryDocument).filter(TreasuryDocument.condominio_id==ctx.tenant_id,TreasuryDocument.report_id==report_id,
            TreasuryDocument.case_id==case_id,TreasuryDocument.kind=='support',TreasuryDocument.state=='ready',TreasuryDocument.document_id.in_(ids)).all()
        if len(documents)!=len(ids):
            denied()
    if body.status=='validada' and ((observation['requires_support'] and (body.method!='soporte_adjunto' or not ids))
            or (body.method=='soporte_adjunto' and not ids)):
        raise HTTPException(422,'Esta validación requiere seleccionar un documento de respaldo adjunto',headers=CACHE)
    latest=db.query(func.max(TreasuryReview.version)).filter_by(condominio_id=ctx.tenant_id,report_id=report_id,case_id=case_id).scalar() or 0
    if body.base_version!=latest:
        raise HTTPException(409,'La observación cambió en otra ventana. Conserva tu texto y actualiza antes de guardar.',headers=CACHE)
    review=TreasuryReview(review_id=str(body.review_id),condominio_id=ctx.tenant_id,report_id=report_id,case_id=case_id,version=latest+1,
        status=body.status,note=body.note,method=body.method,document_ids=ids,fingerprint=fingerprint,created_by=actor_id)
    db.add(review)
    audit(db,actor_audit,ctx,review.review_id,'treasury.review.record',report_id=report_id,case_id=case_id,version=review.version,status=review.status)
    commit(db)
    return review_data(review)
