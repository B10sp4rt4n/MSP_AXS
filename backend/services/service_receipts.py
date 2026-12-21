"""Authenticated service operations, durable intents and private receipt delivery."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import uuid

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

from backend.core.security_denial import SecurityDenial
from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import AccessLevel, Casa, Condominio, UserTenantScope
from backend.db.core.service_models import HousingRelationship, ServiceAccount, ServiceModuleSettings
from backend.db.core.service_document_models import ServiceBill, ServiceDocumentVersion, ServiceStorageLimit, ServiceUpload
from backend.db.gov import Authority, AuthorityType, GovStatus
from backend.services.event_outbox import encolar_evento
from backend.services.service_access import _live, _policies, _relationship, _scopes, decide_service_access
from backend.services.service_files import PrivateServiceStore, normalize_document
from backend.services.services_schema import cfe_reading_enabled

CACHE = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}
BILL_FIELDS = ('reference', 'period_start', 'period_end', 'issued_on', 'due_on', 'amount', 'currency')


@dataclass(frozen=True)
class ServiceContext:
    tenant_id: str
    relationship_id: str | None = None
    admin_scope_id: int | None = None
    purpose: str = 'gestion_personal'


def now():
    return datetime.now(timezone.utc)


def denied(status=403):
    raise SecurityDenial(status, 'El recurso no está disponible para este acceso', headers=CACHE)


def unavailable():
    raise HTTPException(503, 'No se pudo confirmar la operación; conserva los datos y vuelve a intentar', headers=CACHE)


def base_context(db, gov, actor_id, ctx):
    if (not ctx.purpose.strip() or len(ctx.purpose) > 80
            or (ctx.relationship_id is not None and ctx.admin_scope_id is not None)):
        denied()
    scopes = _scopes(db, actor_id, ctx.tenant_id)
    if not scopes:
        denied()
    _set_postgres_tenant(db, ctx.tenant_id)
    settings = db.query(ServiceModuleSettings).populate_existing().filter_by(condominio_id=ctx.tenant_id).one_or_none()
    if not settings or not settings.enabled:
        denied()
    if ctx.relationship_id and not _relationship(db, ctx.relationship_id, actor_id, ctx.tenant_id, now()):
        denied()
    if ctx.admin_scope_id is not None and not any(s.id == ctx.admin_scope_id and s.access_level == AccessLevel.ADMIN_CONDOMINIO for s in scopes):
        denied()
    return settings, scopes


def require_policy(gov, ctx, action):
    try:
        result = _policies(gov, ctx.tenant_id, action, now())
    except SQLAlchemyError:
        unavailable()
    if not result:
        denied()
    return result


def governed_administrator(db, gov, actor_id, ctx, action):
    base_context(db, gov, actor_id, ctx)
    if ctx.admin_scope_id is None:
        denied()
    versions = require_policy(gov, ctx, action)
    authority = gov.query(Authority).populate_existing().filter_by(
        identity_id=actor_id, tipo=AuthorityType.FIRST_TIER, tenant_id=ctx.tenant_id,
        estado=GovStatus.ACTIVO, revoked_at=None).first()
    if not authority:
        denied()
    return versions


def validator_authority(db, gov, actor_id, ctx):
    return governed_administrator(db, gov, actor_id, ctx, 'relationship.validate')


def check_account(db, gov, actor_id, ctx, account_id, action):
    decision = decide_service_access(db, gov, actor_id=actor_id, tenant_id=ctx.tenant_id,
        account_id=account_id, action=action, purpose=ctx.purpose,
        relationship_id=ctx.relationship_id, admin_scope_id=ctx.admin_scope_id)
    if not decision.allowed:
        if decision.reason == 'DEPENDENCY_UNAVAILABLE':
            unavailable()
        denied(404)
    return decision


def audit(db, actor_audit, ctx, entity_id, action, *, versions=(), outcome='exito', **metadata):
    # No document content, file names, financial fields or service references.
    encolar_evento(db, ctx.tenant_id, entity_id, {**actor_audit, 'entidad': 'servicio', 'accion': action}, resultado=outcome,
        metadata={'relationship_id': ctx.relationship_id, 'admin_scope_id': ctx.admin_scope_id,
                  'purpose_hash': hashlib.sha256(ctx.purpose.encode()).hexdigest(),
                  'policy_versions': list(versions), **metadata})


def commit(db):
    try:
        db.commit()
    except Exception:
        db.rollback()
        unavailable()


def contexts(db, gov, actor_id, actor_audit):
    tenants = sorted({s[0] for s in db.query(UserTenantScope.tenant_id).filter_by(usuario_id=actor_id).all()})
    result = []
    for tenant in tenants:
        scopes = _scopes(db, actor_id, tenant)
        if not scopes:
            continue
        _set_postgres_tenant(db, tenant)
        config = db.query(ServiceModuleSettings).populate_existing().filter_by(condominio_id=tenant, enabled=True).one_or_none()
        if not config:
            continue
        condo = db.query(Condominio).filter_by(condominio_id=tenant).one()
        current = []
        for rel in db.query(HousingRelationship).populate_existing().filter_by(condominio_id=tenant, usuario_id=actor_id).all():
            if not _live(rel, now()):
                continue
            house = db.query(Casa).filter_by(condominio_id=tenant, casa_id=rel.casa_id).one()
            current.append({'id': 'v:' + rel.relationship_id, 'tenant_id': tenant,
                'relationship_id': rel.relationship_id, 'admin_scope_id': None, 'kind': 'vivienda',
                'purpose': 'gestion_personal', 'label': f'{condo.nombre} · Vivienda {house.numero} · {rel.kind}',
                'timezone': config.timezone_name, 'can_create': bool(_policies(gov, tenant, 'service.create', now())),
                'can_validate': False})
        for scope in scopes:
            if scope.access_level != AccessLevel.ADMIN_CONDOMINIO:
                continue
            authority = gov.query(Authority).filter_by(identity_id=actor_id, tipo=AuthorityType.FIRST_TIER,
                tenant_id=tenant, estado=GovStatus.ACTIVO, revoked_at=None).first()
            current.append({'id': f'c:{tenant}:{scope.id}', 'tenant_id': tenant, 'relationship_id': None,
                'admin_scope_id': scope.id, 'kind': 'comunes', 'purpose': 'gestion_comun',
                'label': f'{condo.nombre} · Servicios comunes', 'timezone': config.timezone_name,
                'can_create': bool(_policies(gov, tenant, 'service.create', now())),
                'can_validate': bool(authority and _policies(gov, tenant, 'relationship.validate', now()))})
        result.extend(current)
        if current:
            audit(db, actor_audit, ServiceContext(tenant), tenant, 'service.contexts.read')
            commit(db)
    return result


def relationship_catalog(db, gov, actor_id, ctx, actor_audit):
    from backend.db.core import Usuario
    versions = validator_authority(db, gov, actor_id, ctx)
    people = []
    ids = db.query(UserTenantScope.usuario_id).filter_by(tenant_id=ctx.tenant_id).distinct().all()
    for (identity,) in ids:
        if _scopes(db, identity, ctx.tenant_id):
            person = db.query(Usuario).filter_by(usuario_id=identity).one()
            people.append({'id': identity, 'name': person.nombre or 'Persona sin nombre'})
    homes = [{'id': h.casa_id, 'number': h.numero} for h in db.query(Casa).filter_by(condominio_id=ctx.tenant_id).order_by(Casa.numero).all()]
    audit(db, actor_audit, ctx, ctx.tenant_id, 'relationship.catalog', versions=versions)
    commit(db)
    return {'people': people, 'homes': homes}


def list_relationships(db, gov, actor_id, ctx, actor_audit):
    versions = validator_authority(db, gov, actor_id, ctx)
    rows = db.query(HousingRelationship).filter_by(condominio_id=ctx.tenant_id).order_by(HousingRelationship.relationship_id).limit(500).all()
    result = [{'relationship_id': r.relationship_id, 'usuario_id': r.usuario_id, 'casa_id': r.casa_id,
               'kind': r.kind, 'version': r.version, 'valid_from': r.valid_from, 'valid_until': r.valid_until,
               'revoked_at': r.revoked_at} for r in rows]
    audit(db, actor_audit, ctx, ctx.tenant_id, 'relationship.list', versions=versions)
    commit(db)
    return result


def validate_relationship(db, gov, actor_id, ctx, body, actor_audit):
    versions = validator_authority(db, gov, actor_id, ctx)
    if not _scopes(db, body.usuario_id, ctx.tenant_id):
        denied(404)
    house = db.query(Casa).filter_by(condominio_id=ctx.tenant_id, casa_id=body.casa_id).one_or_none()
    if not house:
        denied(404)
    # Serialize declarations/retries within this condominium.
    db.query(Condominio).filter_by(condominio_id=ctx.tenant_id).with_for_update().one()
    identity = str(body.relationship_id)
    values = body.model_dump(exclude={'relationship_id'})
    if 'valid_from' not in body.model_fields_set:
        values.pop('valid_from')
    row = db.query(HousingRelationship).populate_existing().filter_by(condominio_id=ctx.tenant_id, relationship_id=identity).one_or_none()
    if row:
        if row.validated_by != actor_id or any(getattr(row, k) != v for k, v in values.items()):
            raise HTTPException(409, 'Este identificador ya corresponde a otra declaración', headers=CACHE)
        return {'relationship_id': identity, 'version': row.version, 'revoked_at': row.revoked_at}
    row = HousingRelationship(relationship_id=identity, condominio_id=ctx.tenant_id, validated_by=actor_id, **values)
    db.add(row)
    audit(db, actor_audit, ctx, identity, 'relationship.validate', versions=versions)
    commit(db)
    return {'relationship_id': identity, 'version': 1, 'revoked_at': None}


def revoke_relationship(db, gov, actor_id, ctx, identity, body, actor_audit):
    versions = validator_authority(db, gov, actor_id, ctx)
    row = db.query(HousingRelationship).populate_existing().filter_by(
        condominio_id=ctx.tenant_id, relationship_id=identity).with_for_update().one_or_none()
    if not row:
        denied(404)
    if row.revoked_at is not None:
        return {'relationship_id': identity, 'version': row.version, 'revoked_at': row.revoked_at}
    if row.version != body.expected_version:
        raise HTTPException(409, 'El vínculo cambió; actualiza la consulta', headers=CACHE)
    row.revoked_at, row.version = now(), row.version + 1
    result = {'relationship_id': identity, 'version': row.version, 'revoked_at': row.revoked_at}
    audit(db, actor_audit, ctx, identity, 'relationship.revoke', versions=versions, version=row.version)
    commit(db)
    return result


def create_account(db, gov, actor_id, ctx, body, actor_audit):
    base_context(db, gov, actor_id, ctx)
    versions = require_policy(gov, ctx, 'service.create')
    if not ctx.relationship_id and ctx.admin_scope_id is None:
        denied()
    rel = _relationship(db, ctx.relationship_id, actor_id, ctx.tenant_id, now())
    db.query(Condominio).filter_by(condominio_id=ctx.tenant_id).with_for_update().one()
    identity = str(body.account_id)
    row = db.query(ServiceAccount).filter_by(condominio_id=ctx.tenant_id, account_id=identity).one_or_none()
    expected = {'alias': body.alias, 'scope': 'particular' if rel else 'comun',
                'custodian_relationship_id': ctx.relationship_id, 'casa_id': rel.casa_id if rel else None}
    if row:
        if any(getattr(row, key) != value for key, value in expected.items()):
            raise HTTPException(409, 'Este identificador corresponde a otro expediente', headers=CACHE)
        return {'account_id': identity, **expected}
    db.add(ServiceAccount(account_id=identity, condominio_id=ctx.tenant_id, **expected))
    audit(db, actor_audit, ctx, identity, 'service.create', versions=versions)
    commit(db)
    return {'account_id': identity, **expected}


def list_accounts(db, gov, actor_id, ctx, actor_audit):
    base_context(db, gov, actor_id, ctx)
    require_policy(gov, ctx, 'service.read')
    result = []
    candidates = db.query(ServiceAccount).filter_by(condominio_id=ctx.tenant_id, archived_at=None)
    if ctx.relationship_id:
        candidates = candidates.filter(ServiceAccount.scope == 'particular')
    elif ctx.admin_scope_id is not None:
        candidates = candidates.filter(ServiceAccount.scope == 'comun')
    for row in candidates.order_by(ServiceAccount.alias, ServiceAccount.account_id).limit(500).all():
        decision = decide_service_access(db, gov, actor_id=actor_id, tenant_id=ctx.tenant_id,
            account_id=row.account_id, action='service.read', purpose=ctx.purpose,
            relationship_id=ctx.relationship_id, admin_scope_id=ctx.admin_scope_id)
        if not decision.allowed:
            continue
        actions = [a for a in ['bill.register', 'document.upload', 'document.read'] if decide_service_access(
            db, gov, actor_id=actor_id, tenant_id=ctx.tenant_id, account_id=row.account_id, action=a,
            purpose=ctx.purpose, relationship_id=ctx.relationship_id, admin_scope_id=ctx.admin_scope_id).allowed]
        if (cfe_reading_enabled() and row.scope == 'particular' and ctx.relationship_id
                and ctx.relationship_id == row.custodian_relationship_id and 'document.read' in actions):
            actions.append('cfe.reading.view')
            if 'bill.register' in actions:
                actions.append('cfe.reading.create')
        result.append({'account_id': row.account_id, 'alias': row.alias, 'scope': row.scope, 'actions': actions})
    audit(db, actor_audit, ctx, ctx.tenant_id, 'service.list')
    commit(db)
    return result


def bill_description(row):
    return {'bill_id': row.bill_id, **{key: str(getattr(row, key)) for key in BILL_FIELDS},
            'current_version': row.current_version, 'created_at': row.created_at}


def list_bills(db, gov, actor_id, ctx, account_id, actor_audit):
    decision = check_account(db, gov, actor_id, ctx, account_id, 'service.read')
    rows = db.query(ServiceBill).filter_by(condominio_id=ctx.tenant_id, account_id=account_id).order_by(
        ServiceBill.period_start.desc(), ServiceBill.bill_id).limit(500).all()
    result = [bill_description(row) for row in rows]
    audit(db, actor_audit, ctx, account_id, 'bill.list', versions=decision.policy_versions)
    commit(db)
    return result


def version_description(db, row):
    upload = db.query(ServiceUpload).filter_by(operation_id=row.version_id, condominio_id=row.condominio_id,
                                               account_id=row.account_id, state='attached').one()
    bill = db.query(ServiceBill).filter_by(bill_id=row.bill_id, condominio_id=row.condominio_id, account_id=row.account_id).one()
    return {'version_id': row.version_id, 'version': row.version, 'bill_id': row.bill_id,
            'status': 'vigente' if row.version == bill.current_version else 'sustituida',
            'created_at': row.created_at, 'mime_type': upload.mime_type,
            'size_bytes': upload.size_bytes, 'sha256': upload.sha256}


def list_versions(db, gov, actor_id, ctx, account_id, bill_id, actor_audit):
    decision = check_account(db, gov, actor_id, ctx, account_id, 'document.read')
    rows = db.query(ServiceDocumentVersion).filter_by(condominio_id=ctx.tenant_id, account_id=account_id,
        bill_id=bill_id).order_by(ServiceDocumentVersion.version.desc()).all()
    result = [version_description(db, row) for row in rows]
    audit(db, actor_audit, ctx, account_id, 'document.list', versions=decision.policy_versions)
    commit(db)
    return result


def lock_account(db, ctx, account_id):
    # Serialize receipt writes without granting UPDATE on immutable custody.
    if db.get_bind().dialect.name == 'postgresql':
        key = int.from_bytes(hashlib.sha256(f'services:{ctx.tenant_id}:{account_id}'.encode()).digest()[:8], 'big', signed=True)
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})


def saved_description(db, gov, actor_id, ctx, row):
    result = version_description(db, row)
    readable = decide_service_access(db, gov, actor_id=actor_id, tenant_id=ctx.tenant_id,
        account_id=row.account_id, action='document.read', purpose=ctx.purpose,
        relationship_id=ctx.relationship_id, admin_scope_id=ctx.admin_scope_id).allowed
    result['duplicate_in_account'] = bool(readable and db.query(ServiceUpload).filter(
        ServiceUpload.condominio_id == ctx.tenant_id, ServiceUpload.account_id == row.account_id,
        ServiceUpload.bill_id != row.bill_id, ServiceUpload.sha256 == result['sha256'],
        ServiceUpload.state == 'attached').first())
    return result


def save_document(db, gov, actor_id, ctx, account_id, bill_id, body, upload, actor_audit, *, new_bill):
    read_decision = check_account(db, gov, actor_id, ctx, account_id, 'document.upload')
    if new_bill:
        check_account(db, gov, actor_id, ctx, account_id, 'bill.register')
    data, mime, digest = normalize_document(upload)
    command = body.model_dump(mode='json')
    fingerprint = hashlib.sha256(json.dumps({'command': command, 'account_id': account_id, 'bill_id': bill_id,
        'new_bill': new_bill, 'sha256': digest, 'mime': mime,
        'context': {'relationship': ctx.relationship_id, 'admin_scope': ctx.admin_scope_id, 'purpose': ctx.purpose}}, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    operation_id = str(body.operation_id)
    # One stable intent exists before any provider I/O. It is also the retry key.
    lock_account(db, ctx, account_id)
    pending = db.query(ServiceUpload).populate_existing().filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, operation_id=operation_id).with_for_update().one_or_none()
    if pending and (pending.fingerprint != fingerprint or pending.actor_id != actor_id):
        raise HTTPException(409, 'El intento ya corresponde a otros datos; revisa el recibo', headers=CACHE)
    if pending and pending.state == 'attached':
        version = db.query(ServiceDocumentVersion).filter_by(version_id=operation_id,
            condominio_id=ctx.tenant_id, account_id=account_id).one()
        return saved_description(db, gov, actor_id, ctx, version)
    if pending and pending.state != 'staged':
        raise HTTPException(409, 'Este intento fue retirado; inicia una nueva carga', headers=CACHE)
    bill = db.query(ServiceBill).populate_existing().filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, bill_id=bill_id).one_or_none()
    if (new_bill and bill) or (not new_bill and (not bill or bill.current_version != body.expected_version)):
        raise HTTPException(409, 'El recibo cambió; actualiza la consulta antes de cargar', headers=CACHE)
    if pending is None:
        # Reserve quota across all accounts of this tenant in one transaction.
        db.query(Condominio).filter_by(condominio_id=ctx.tenant_id).with_for_update().one()
        quota = db.query(ServiceStorageLimit).filter_by(condominio_id=ctx.tenant_id).one_or_none()
        if quota is None:
            raise HTTPException(503, 'La capacidad de almacenamiento aún no está configurada', headers=CACHE)
        used, files = db.query(func.coalesce(func.sum(ServiceUpload.size_bytes), 0), func.count()).filter(
            ServiceUpload.condominio_id == ctx.tenant_id, ServiceUpload.state != 'deleted').one()
        if used + len(data) > quota.max_bytes or files + 1 > quota.max_files:
            raise HTTPException(409, 'No hay capacidad disponible para esta carga; solicita revisión', headers=CACHE)
        suffix = {'application/pdf': '.pdf', 'image/jpeg': '.jpg', 'image/png': '.png'}[mime]
        key = f'axs-servicios/{hashlib.sha256(ctx.tenant_id.encode()).hexdigest()[:24]}/{uuid.uuid4().hex}{suffix}'
        pending = ServiceUpload(operation_id=operation_id, condominio_id=ctx.tenant_id, account_id=account_id,
            bill_id=bill_id, actor_id=actor_id, fingerprint=fingerprint, blob_key=key,
            sha256=digest, size_bytes=len(data), mime_type=mime, state='staged')
        db.add(pending)
        audit(db, actor_audit, ctx, operation_id, 'document.stage', versions=read_decision.policy_versions, grant_id=read_decision.grant_id)
        commit(db)
    key = pending.blob_key
    db.rollback()  # release all DB transactions before provider I/O
    store = PrivateServiceStore()
    try:
        store.put(key, data, mime)
    except Exception:
        # A timed-out or duplicate put may already have succeeded. Never delete
        # an ambiguous object: a committed concurrent retry could reference it.
        try:
            existing = store.read(key)
            if len(existing) != len(data) or hashlib.sha256(existing).hexdigest() != digest:
                unavailable()
        except Exception:
            unavailable()
    decision = check_account(db, gov, actor_id, ctx, account_id, 'document.upload')
    if new_bill:
        check_account(db, gov, actor_id, ctx, account_id, 'bill.register')
    lock_account(db, ctx, account_id)
    pending = db.query(ServiceUpload).populate_existing().filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, operation_id=operation_id).with_for_update().one()
    if pending.state == 'attached':
        row = db.query(ServiceDocumentVersion).filter_by(version_id=operation_id,
            condominio_id=ctx.tenant_id, account_id=account_id).one()
        return saved_description(db, gov, actor_id, ctx, row)
    if pending.state != 'staged':
        raise HTTPException(409, 'La carga fue retirada; inicia un nuevo intento', headers=CACHE)
    bill = db.query(ServiceBill).populate_existing().filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, bill_id=bill_id).with_for_update().one_or_none()
    if new_bill:
        if bill:
            raise HTTPException(409, 'Este recibo ya existe; actualiza la consulta', headers=CACHE)
        values = body.model_dump(include=set(BILL_FIELDS))
        bill = ServiceBill(bill_id=bill_id, condominio_id=ctx.tenant_id, account_id=account_id,
            current_version=1, created_by=actor_id, **values)
        db.add(bill)
        db.flush()
    else:
        if not bill or bill.current_version != body.expected_version:
            raise HTTPException(409, 'Hay una versión más reciente; actualiza la consulta', headers=CACHE)
        bill.current_version += 1
    row = ServiceDocumentVersion(version_id=operation_id, condominio_id=ctx.tenant_id, account_id=account_id,
        bill_id=bill_id, version=bill.current_version, created_by=actor_id)
    db.add(row)
    db.flush()
    pending.state = 'attached'
    db.flush()
    result = saved_description(db, gov, actor_id, ctx, row)
    audit(db, actor_audit, ctx, row.version_id, 'bill.register' if new_bill else 'document.replace',
          versions=decision.policy_versions, bill_id=bill_id, version=row.version, sha256=digest, grant_id=decision.grant_id)
    commit(db)
    return result


def read_document(db, gov, actor_id, ctx, account_id, bill_id, version_id, actor_audit):
    check_account(db, gov, actor_id, ctx, account_id, 'document.read')
    def lookup():
        return db.query(ServiceDocumentVersion).populate_existing().filter_by(condominio_id=ctx.tenant_id,
            account_id=account_id, bill_id=bill_id, version_id=version_id).one_or_none()
    row = lookup()
    if row is None:
        denied(404)
    source = db.query(ServiceUpload).populate_existing().filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, operation_id=row.version_id, state='attached').one()
    key, mime, digest, length, version = source.blob_key, source.mime_type, source.sha256, source.size_bytes, row.version
    db.rollback()
    try:
        data = PrivateServiceStore().read(key)
    except Exception:
        unavailable()
    if len(data) != length or hashlib.sha256(data).hexdigest() != digest:
        unavailable()
    decision = check_account(db, gov, actor_id, ctx, account_id, 'document.read')
    if lookup() is None:
        denied(404)
    current = db.query(ServiceUpload).populate_existing().filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, operation_id=version_id, state='attached').one_or_none()
    if not current or (current.blob_key, current.sha256, current.size_bytes, current.mime_type) != (key, digest, length, mime):
        denied(404)
    audit(db, actor_audit, ctx, version_id, 'document.read', versions=decision.policy_versions,
          bill_id=bill_id, version=version, grant_id=decision.grant_id)
    commit(db)
    return data, mime, version


def cleanup_uploads(db, gov, actor_id, ctx, actor_audit, *, limit=25):
    """Explicit governed maintenance; no scheduled deletion or document deletion.

    Only unattached intents older than one hour can be claimed. Crashed cleanup
    resumes cleanup_pending. Attached versions are never selected or deleted.
    """
    versions = governed_administrator(db, gov, actor_id, ctx, 'document.cleanup')
    ids = [r[0] for r in db.query(ServiceUpload.operation_id).filter(
        ServiceUpload.condominio_id == ctx.tenant_id,
        ServiceUpload.state.in_(['staged', 'cleanup_pending']),
        ServiceUpload.created_at < now()-timedelta(hours=1)).limit(limit).all()]
    cleaned = 0
    for identity in ids:
        governed_administrator(db, gov, actor_id, ctx, 'document.cleanup')
        row = db.query(ServiceUpload).filter_by(condominio_id=ctx.tenant_id, operation_id=identity).with_for_update().one()
        if row.state not in {'staged', 'cleanup_pending'} or db.query(ServiceDocumentVersion).filter_by(version_id=identity).first():
            db.rollback()
            continue
        row.state = 'cleanup_pending'
        key = row.blob_key
        audit(db, actor_audit, ctx, identity, 'document.cleanup.claim', versions=versions)
        commit(db)
        db.rollback()
        try:
            PrivateServiceStore().delete(key)
        except Exception:
            continue  # durable claim remains for the next explicit attempt
        governed_administrator(db, gov, actor_id, ctx, 'document.cleanup')
        row = db.query(ServiceUpload).filter_by(condominio_id=ctx.tenant_id, operation_id=identity).with_for_update().one()
        row.state = 'deleted'
        audit(db, actor_audit, ctx, identity, 'document.cleanup.complete', versions=versions)
        commit(db)
        cleaned += 1
    return {'cleaned': cleaned}
