"""CFE reading over an existing private document, without editing its receipt."""
from fastapi import HTTPException

from backend.db.core.service_document_models import (
    ServiceBill, ServiceDocumentVersion, ServiceReceiptReading, ServiceReceiptReadingReview, ServiceUpload,
)
from backend.services import service_receipts as service
from backend.services.cfe_receipt_reader import MAX_READING_BYTES, PARSER_VERSION, ReadingUnavailable, extract
from backend.services.services_schema import cfe_reading_enabled, cfe_review_enabled


def authorize(db, gov, actor_id, ctx, account_id, *, create=False):
    if not cfe_reading_enabled() or not ctx.relationship_id or ctx.admin_scope_id is not None:
        service.denied(404)
    decision = service.check_account(db, gov, actor_id, ctx, account_id, 'document.read')
    if decision.reason != 'DIRECT':
        service.denied(404)
    versions = set(decision.policy_versions)
    if create:
        write = service.check_account(db, gov, actor_id, ctx, account_id, 'bill.register')
        if write.reason != 'DIRECT':
            service.denied(404)
        versions.update(write.policy_versions)
    return tuple(sorted(versions))


def locate(db, ctx, account_id, bill_id, version_id):
    bill = db.query(ServiceBill).populate_existing().filter_by(
        condominio_id=ctx.tenant_id, account_id=account_id, bill_id=bill_id).one_or_none()
    if bill is None:
        service.denied(404)
    row = db.query(ServiceDocumentVersion).populate_existing().filter_by(
        condominio_id=ctx.tenant_id, account_id=account_id, bill_id=bill_id,
        version_id=version_id, version=bill.current_version).one_or_none()
    if row is None:
        service.denied(404)
    src = db.query(ServiceUpload).populate_existing().filter_by(
        condominio_id=ctx.tenant_id, account_id=account_id, bill_id=bill_id,
        operation_id=version_id, state='attached').one_or_none()
    if src is None:
        service.denied(404)
    return bill, row.version, src


def existing(db, ctx, account_id, bill_id, version):
    return db.query(ServiceReceiptReading).filter_by(condominio_id=ctx.tenant_id,
        account_id=account_id, bill_id=bill_id, source_version=version).one_or_none()


def existing_review(db, row):
    return db.get(ServiceReceiptReadingReview, (row.condominio_id, row.bill_id, row.source_version))


def describe(row, bill, review=None):
    draft = row.data
    stored_period = (bill.period_start.isoformat(), bill.period_end.isoformat())
    result = {'status': review.decision if review else 'pending_review',
            'parser_version': row.parser_version, 'source_version': row.source_version,
            'created_at': row.created_at, 'data': draft,
            'period_matches_receipt': stored_period == (draft['period_start'], draft['period_end'])}
    if cfe_review_enabled():
        result['review_enabled'] = True
        result['reviewed_at'] = review.reviewed_at if review else None
    return result


def get(db, gov, actor_id, ctx, account_id, bill_id, version_id, actor_audit):
    policies = authorize(db, gov, actor_id, ctx, account_id)
    bill, version, _source = locate(db, ctx, account_id, bill_id, version_id)
    row = existing(db, ctx, account_id, bill_id, version)
    if row is None:
        return None
    result = describe(row, bill, existing_review(db, row) if cfe_review_enabled() else None)
    service.audit(db, actor_audit, ctx, version_id, 'document.reading.view',
                  versions=policies, bill_id=bill_id, version=version, parser=row.parser_version)
    service.commit(db)
    return result


def record_review(db, gov, actor_id, ctx, account_id, bill_id, version_id, decision, actor_audit):
    if not cfe_review_enabled():
        service.denied(404)
    authorize(db, gov, actor_id, ctx, account_id, create=True)
    # The same account lock protects replacements. Resolve the active PDF again after acquiring it.
    service.lock_account(db, ctx, account_id)
    policies = authorize(db, gov, actor_id, ctx, account_id, create=True)
    bill, version, _source = locate(db, ctx, account_id, bill_id, version_id)
    row = existing(db, ctx, account_id, bill_id, version)
    if row is None:
        raise HTTPException(409, 'Genera la ficha de esta versión antes de revisarla.')
    prior = existing_review(db, row)
    if prior:
        if prior.decision != decision:
            raise HTTPException(409, 'Esta versión ya tiene una decisión. Actualiza el recibo para consultarla.')
        return describe(row, bill, prior)
    review = ServiceReceiptReadingReview(condominio_id=ctx.tenant_id, bill_id=bill_id,
        source_version=version, decision=decision, reviewed_by=actor_id)
    db.add(review)
    db.flush()
    result = describe(row, bill, review)
    service.audit(db, actor_audit, ctx, version_id, 'document.reading.review',
                  versions=policies, bill_id=bill_id, version=version, decision=decision)
    service.commit(db)
    return result


def create(db, gov, actor_id, ctx, account_id, bill_id, version_id, actor_audit):
    authorize(db, gov, actor_id, ctx, account_id, create=True)
    _bill, version, source = locate(db, ctx, account_id, bill_id, version_id)
    if source.mime_type != 'application/pdf':
        raise HTTPException(422, 'La lectura sólo admite recibos PDF de CFE con texto legible.')
    if source.size_bytes > MAX_READING_BYTES:
        raise HTTPException(422, 'El PDF supera el límite de lectura de 2 MiB.')
    if existing(db, ctx, account_id, bill_id, version) is not None:
        return get(db, gov, actor_id, ctx, account_id, bill_id, version_id, actor_audit)
    data, mime, read_version = service.read_document(
        db, gov, actor_id, ctx, account_id, bill_id, version_id, actor_audit)
    if read_version != version or mime != 'application/pdf':
        service.denied(404)
    try:
        draft = extract(data)
    except ReadingUnavailable:
        raise HTTPException(422, 'No se pudo separar este recibo de CFE con confianza; el expediente no se modificó.')

    # Recheck live access and document version after outside work; serialize
    # with document replacements and concurrent attempts for this account.
    authorize(db, gov, actor_id, ctx, account_id, create=True)
    service.lock_account(db, ctx, account_id)
    policies = authorize(db, gov, actor_id, ctx, account_id, create=True)
    bill, version, _ = locate(db, ctx, account_id, bill_id, version_id)
    row = existing(db, ctx, account_id, bill_id, version)
    if row is not None:
        return get(db, gov, actor_id, ctx, account_id, bill_id, version_id, actor_audit)
    row = ServiceReceiptReading(condominio_id=ctx.tenant_id, account_id=account_id,
        bill_id=bill_id, source_version=version, created_by=actor_id,
        parser_version=PARSER_VERSION, data=draft)
    db.add(row)
    db.flush()
    result = describe(row, bill)
    service.audit(db, actor_audit, ctx, version_id, 'document.reading.create',
                  versions=policies, bill_id=bill_id, version=version, parser=PARSER_VERSION)
    service.commit(db)
    return result
