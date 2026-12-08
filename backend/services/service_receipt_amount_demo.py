"""Disposable sandbox pilot: no general sharing and no access to a source file."""
from dataclasses import replace
from datetime import timedelta
import os

from fastapi import HTTPException
from pydantic import Field, ValidationError
from sqlalchemy import and_, or_

from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core.service_document_models import ServiceReceiptAmountGrant, ServiceReceiptAmountOpening
from backend.services import service_receipt_readings as readings, service_receipts as service
from backend.services.service_inputs import StrictInput
from backend.services.services_schema import cfe_amount_demo_enabled


PURPOSE = 'revisar_importe_recibo'
INVITATION_TTL = timedelta(hours=24)
READING_TTL = timedelta(minutes=10)


class Demo(StrictInput):
    tenant_id: str = Field(min_length=1, max_length=100)
    issuer_id: str = Field(min_length=1, max_length=100)
    recipient_id: str = Field(min_length=1, max_length=100)
    pdf_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


def configuration(tenant_id):
    if not cfe_amount_demo_enabled():
        service.denied(404)
    try:
        demo = Demo.model_validate_json(os.environ['AXS_SERVICES_AMOUNT_GRANT_DEMO'])
    except ValidationError:
        service.denied(404)
    if demo.tenant_id != tenant_id or demo.issuer_id == demo.recipient_id:
        service.denied(404)
    return demo


def issuer_policies(db, gov, ctx, actor_id, account_id):
    versions = readings.authorize(db, gov, actor_id, ctx, account_id)
    decision = service.check_account(db, gov, actor_id, ctx, account_id, 'document.share')
    if decision.reason != 'DIRECT':
        service.denied(404)
    return tuple(sorted(set(versions) | set(decision.policy_versions)))


def confirmed_draft(db, ctx, demo, account_id, bill_id, document_id):
    _bill, version, source = readings.locate(db, ctx, account_id, bill_id, document_id)
    if source.sha256 != demo.pdf_sha256:
        service.denied(404)
    row = readings.existing(db, ctx, account_id, bill_id, version)
    review = readings.existing_review(db, row) if row else None
    if not review or review.decision != 'confirmed':
        service.denied(404)
    return row


def grant_info(grant):
    return {'grant_id': grant.grant_id, 'purpose': PURPOSE, 'invitation_expires_at': grant.expires_at}


def recipient_context(db, actor_id, tenant_id):
    demo = configuration(tenant_id)
    if actor_id != demo.recipient_id or not service._scopes(db, actor_id, tenant_id):
        service.denied(404)
    _set_postgres_tenant(db, tenant_id)
    return demo, service.ServiceContext(tenant_id, purpose=PURPOSE)


def inbox(db, actor_id, tenant_id):
    demo, _ctx = recipient_context(db, actor_id, tenant_id)
    issued, opened = ServiceReceiptAmountGrant, ServiceReceiptAmountOpening
    now = service.now()
    records = db.query(issued, opened).select_from(issued).outerjoin(opened, and_(opened.condominio_id == issued.condominio_id,
        opened.grant_id == issued.grant_id)).filter(issued.condominio_id == tenant_id,
        issued.recipient_id == actor_id, issued.issuer_id == demo.issuer_id).filter(or_(
            and_(opened.grant_id.is_(None), issued.expires_at > now), opened.expires_at > now,
        )).order_by(issued.issued_at.desc(), issued.grant_id).limit(20).all()
    return [{**grant_info(grant), 'status': 'open' if opening else 'invited',
             'reading_expires_at': opening.expires_at if opening else None} for grant, opening in records]


def issue(db, gov, actor_id, ctx, account_id, bill_id, document_id, request, audit):
    demo = configuration(ctx.tenant_id)
    if actor_id != demo.issuer_id or request.recipient_id != demo.recipient_id:
        service.denied(404)
    ctx = replace(ctx, purpose=PURPOSE)
    issuer_policies(db, gov, ctx, actor_id, account_id)
    service.lock_account(db, ctx, account_id)
    policies = issuer_policies(db, gov, ctx, actor_id, account_id)
    if not service._scopes(db, demo.recipient_id, ctx.tenant_id):
        service.denied(404)
    draft = confirmed_draft(db, ctx, demo, account_id, bill_id, document_id)
    uid = str(request.grant_id)
    existing = db.get(ServiceReceiptAmountGrant, (ctx.tenant_id, uid))
    if existing:
        if (existing.issuer_id, existing.recipient_id, existing.issuer_relationship_id,
            existing.account_id, existing.bill_id, existing.document_id) != (
                actor_id, demo.recipient_id, ctx.relationship_id, account_id, bill_id, document_id):
            raise HTTPException(409, 'El identificador corresponde a otra autorización.')
        return grant_info(existing)
    created = service.now()
    deadline = created + INVITATION_TTL
    grant = ServiceReceiptAmountGrant(condominio_id=ctx.tenant_id, grant_id=uid, bill_id=bill_id,
        account_id=account_id, source_version=draft.source_version, document_id=document_id, issuer_id=actor_id,
        issuer_relationship_id=ctx.relationship_id, recipient_id=demo.recipient_id, issued_at=created, expires_at=deadline)
    db.add(grant)
    db.flush()
    service.audit(db, audit, ctx, uid, 'document.amount_demo.invite', versions=policies, version=draft.source_version,
                  recipient_id=demo.recipient_id, channel='in_app', invite_seconds=int(INVITATION_TTL.total_seconds()))
    service.commit(db)
    return {'grant_id': uid, 'purpose': PURPOSE, 'invitation_expires_at': deadline}


def expired(db, ctx, grant_id, audit, action, reason):
    _set_postgres_tenant(db, ctx.tenant_id)
    service.audit(db, audit, ctx, grant_id, action, outcome='denegado', reason=reason)
    service.commit(db)
    raise HTTPException(410, 'La invitación o el permiso de consulta venció.')


def recipient_grant(db, actor_id, tenant_id, uid):
    demo, ctx = recipient_context(db, actor_id, tenant_id)
    grant = db.get(ServiceReceiptAmountGrant, (tenant_id, uid))
    if not grant or grant.recipient_id != actor_id or grant.issuer_id != demo.issuer_id:
        service.denied(404)
    return demo, ctx, grant


def current_approved_draft(db, gov, actor_id, ctx, demo, grant):
    service.lock_account(db, ctx, grant.account_id)
    if not service._scopes(db, actor_id, ctx.tenant_id):
        service.denied(404)
    owner_ctx = replace(ctx, relationship_id=grant.issuer_relationship_id)
    policies = issuer_policies(db, gov, owner_ctx, grant.issuer_id, grant.account_id)
    draft = confirmed_draft(db, owner_ctx, demo, grant.account_id, grant.bill_id, grant.document_id)
    if draft.source_version != grant.source_version:
        service.denied(404)
    return draft, policies


def activate(db, gov, actor_id, tenant_id, uid, audit):
    demo, ctx, grant = recipient_grant(db, actor_id, tenant_id, uid)
    action = 'document.amount_demo.open'
    draft, policies = current_approved_draft(db, gov, actor_id, ctx, demo, grant)
    opening = db.get(ServiceReceiptAmountOpening, (tenant_id, uid))
    now = service.now()
    if opening:
        if now >= opening.expires_at:
            expired(db, ctx, uid, audit, action, 'reading_expired')
        return {'grant_id': uid, 'purpose': PURPOSE, 'reading_expires_at': opening.expires_at}
    if now >= grant.expires_at:
        expired(db, ctx, uid, audit, action, 'invitation_expired')
    deadline = now + READING_TTL
    db.add(ServiceReceiptAmountOpening(condominio_id=tenant_id, grant_id=uid, opened_at=now, expires_at=deadline))
    db.flush()
    service.audit(db, audit, ctx, uid, action, versions=policies, version=draft.source_version,
                  reading_seconds=int(READING_TTL.total_seconds()))
    service.commit(db)
    return {'grant_id': uid, 'purpose': PURPOSE, 'reading_expires_at': deadline}


def use(db, gov, actor_id, tenant_id, uid, audit):
    demo, ctx, grant = recipient_grant(db, actor_id, tenant_id, uid)
    action = 'document.amount_demo.read'
    opening = db.get(ServiceReceiptAmountOpening, (tenant_id, uid))
    if not opening:
        if service.now() >= grant.expires_at:
            expired(db, ctx, uid, audit, action, 'invitation_expired')
        raise HTTPException(409, 'Abre la ficha expresamente para iniciar la lectura.')
    deadline = opening.expires_at
    if service.now() >= deadline:
        expired(db, ctx, uid, audit, action, 'reading_expired')
    draft, policies = current_approved_draft(db, gov, actor_id, ctx, demo, grant)
    if service.now() >= deadline:
        expired(db, ctx, uid, audit, action, 'reading_expired')
    data = draft.data
    result = {'purpose': PURPOSE, 'reading_expires_at': deadline, 'period_start': data['period_start'],
              'period_end': data['period_end'], 'receipt_total': data['charges']['total'],
              'amount_due': data['displayed_total'], 'currency': data['currency']}
    service.audit(db, audit, ctx, uid, action, versions=policies, version=draft.source_version)
    service.commit(db)
    # A slow audit commit must not release information after the authorized window.
    if service.now() >= deadline:
        expired(db, ctx, uid, audit, action, 'reading_expired')
    return result
