"""Invitation and explicit ten-minute reading, entirely synthetic."""
from datetime import timedelta
import hashlib
import json
import uuid

from backend.db.core import EventOutbox
from backend.db.core.service_document_models import ServiceReceiptAmountGrant, ServiceReceiptAmountOpening
from backend.db.event.models import Event
from backend.services import service_receipts as service
from backend.services.event_outbox import publicar_evento
from tests.test_reglas_acceso import headers
from tests.test_service_receipt_readings import reading_path, sample_pdf
from tests.test_service_receipts import command, path, receipts, send


def pilot(monkeypatch, content):
    monkeypatch.setenv('APP_ENV', 'test')
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    monkeypatch.setenv('AXS_SERVICES_CFE_REVIEW_ENABLED', 'true')
    monkeypatch.setenv('AXS_SERVICES_AMOUNT_GRANT_DEMO', json.dumps({
        'tenant_id': 'a', 'issuer_id': 'alice', 'recipient_id': 'bob',
        'pdf_sha256': hashlib.sha256(content).hexdigest(),
    }))


def issue_url(body):
    return path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/lectura/permiso-importe')


def recipient_url(grant, tenant='a', action='importe'):
    return f'/servicios/{tenant}/lecturas-compartidas/{grant["grant_id"]}/{action}'


def inbox_url(tenant='a'):
    return f'/servicios/{tenant}/lecturas-compartidas/avisos'


def create_fictional_draft(data, content):
    body = command()
    response = send(data, body, file=('fixture.pdf', content, 'application/pdf'))
    assert response.status_code == 200, response.text
    response = data.client.post(reading_path(body), headers=headers('alice', 'RESIDENTE'))
    assert response.status_code == 200, response.text
    return body


def confirm_fictional_draft(data, body):
    response = data.client.post(reading_path(body, review=True), headers=headers('alice', 'RESIDENTE'),
                                json={'decision': 'confirmed'})
    assert response.status_code == 200, response.text


def test_temporary_projection_authorized_use_and_expiry_are_audited(receipts, db_event_session, monkeypatch):
    content = sample_pdf()
    pilot(monkeypatch, content)
    body = create_fictional_draft(receipts, content)
    alice, bob = headers('alice', 'RESIDENTE'), headers('bob', 'RESIDENTE')
    url = issue_url(body)
    grant = {'grant_id': str(uuid.uuid4()), 'recipient_id': 'bob'}
    assert receipts.client.post(url, headers=alice, json=grant).status_code == 404
    confirm_fictional_draft(receipts, body)
    now = [service.now()]
    monkeypatch.setattr(service, 'now', lambda: now[0])
    claim = receipts.client.post(url, headers=alice, json=grant)
    assert claim.status_code == 200, claim.text
    assert set(claim.json()) == {'grant_id', 'purpose', 'invitation_expires_at'}
    assert receipts.client.post(url, headers=alice, json={**grant, 'recipient_id': 'owner'}).status_code == 404
    protected = recipient_url(grant)
    activate = recipient_url(grant, action='abrir')
    assert receipts.client.post(protected, headers=alice).status_code == 404
    assert receipts.client.post(activate, headers=alice).status_code == 404
    assert receipts.client.post(protected, headers=headers('owner', 'RESIDENTE')).status_code == 404
    assert receipts.client.post(recipient_url(grant, 'b'), headers=bob).status_code == 404
    assert receipts.client.get(path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/archivo',
                                 relationship='rel_bob'), headers=bob).status_code == 404
    now[0] += timedelta(hours=23, minutes=59, seconds=59)
    assert receipts.client.get(inbox_url(), headers=alice).status_code == 404
    notice = receipts.client.get(inbox_url(), headers=bob)
    assert notice.status_code == 200 and notice.headers['cache-control'] == 'private, no-store'
    assert notice.json() == [{**claim.json(), 'status': 'invited', 'reading_expires_at': None}]
    assert receipts.client.get(activate, headers=bob).status_code == 405
    assert receipts.client.post(protected, headers=bob).status_code == 409
    assert receipts.db.query(ServiceReceiptAmountOpening).count() == 0
    opened = receipts.client.post(activate, headers=bob)
    assert opened.status_code == 200, opened.text
    assert set(opened.json()) == {'grant_id', 'purpose', 'reading_expires_at'}
    assert receipts.db.query(ServiceReceiptAmountOpening).one().expires_at == now[0] + timedelta(minutes=10)
    now[0] += timedelta(minutes=9, seconds=59, milliseconds=999)
    assert receipts.client.post(activate, headers=bob).json() == opened.json()
    assert receipts.client.get(inbox_url(), headers=bob).json()[0]['status'] == 'open'
    allowed = receipts.client.post(protected, headers=bob)
    assert allowed.status_code == 200, allowed.text
    assert allowed.headers['cache-control'] == 'private, no-store'
    assert allowed.json() == {'period_start': '2026-09-01', 'period_end': '2026-11-01', 'receipt_total': '262.20',
                              'amount_due': '262.00', 'currency': 'MXN', 'purpose': 'revisar_importe_recibo',
                              'reading_expires_at': opened.json()['reading_expires_at']}
    assert receipts.store.puts == receipts.store.reads == 1
    now[0] += timedelta(milliseconds=1)
    retry = receipts.client.post(url, headers=alice, json=grant)
    assert retry.json() == claim.json()
    missed = receipts.client.post(protected, headers=bob)
    assert missed.status_code == 410 and 'receipt_total' not in missed.text and '262.20' not in missed.text
    assert missed.headers['cache-control'] == 'private, no-store'
    assert receipts.client.get(inbox_url(), headers=bob).json() == []
    assert receipts.db.query(ServiceReceiptAmountGrant).count() == 1
    events = [r.payload for r in receipts.db.query(EventOutbox).all() if r.payload['entidad_id'] == grant['grant_id']]
    assert {(x['accion'], x['identity_id'], x['resultado']) for x in events} == {
        ('document.amount_demo.invite', 'alice', 'exito'), ('document.amount_demo.open', 'bob', 'exito'),
        ('document.amount_demo.read', 'bob', 'exito'),
        ('document.amount_demo.read', 'bob', 'denegado'),
    }
    assert len(events) == 4 and '262.20' not in str(events) and '262.00' not in str(events)
    for event in events:
        publicar_evento(db_event_session, event)
        publicar_evento(db_event_session, event)
    stored = db_event_session.query(Event).filter_by(entidad_id=grant['grant_id']).all()
    assert len(stored) == 4 and {e.event_uid for e in stored} == {e['event_uid'] for e in events}


def test_invitation_that_is_not_opened_expires_at_24_hours(receipts, monkeypatch):
    content = sample_pdf()
    pilot(monkeypatch, content)
    body = create_fictional_draft(receipts, content)
    confirm_fictional_draft(receipts, body)
    now = [service.now()]
    monkeypatch.setattr(service, 'now', lambda: now[0])
    alice, bob = headers('alice', 'RESIDENTE'), headers('bob', 'RESIDENTE')
    grant = {'grant_id': str(uuid.uuid4()), 'recipient_id': 'bob'}
    assert receipts.client.post(issue_url(body), headers=alice, json=grant).status_code == 200
    now[0] += timedelta(hours=24)
    assert receipts.client.get(inbox_url(), headers=bob).json() == []
    assert receipts.client.post(recipient_url(grant, action='abrir'), headers=bob).status_code == 410
    assert receipts.db.query(ServiceReceiptAmountOpening).count() == 0
    denied = [e.payload for e in receipts.db.query(EventOutbox) if e.payload['resultado'] == 'denegado']
    assert len(denied) == 1 and denied[0]['metadata_json']['reason'] == 'invitation_expired'


def test_temporary_lookup_does_not_return_amounts_if_audit_fails(receipts, monkeypatch):
    content = sample_pdf()
    pilot(monkeypatch, content)
    body = create_fictional_draft(receipts, content)
    confirm_fictional_draft(receipts, body)
    grant = {'grant_id': str(uuid.uuid4()), 'recipient_id': 'bob'}
    assert receipts.client.post(issue_url(body), headers=headers('alice', 'RESIDENTE'), json=grant).status_code == 200
    bob = headers('bob', 'RESIDENTE')
    assert receipts.client.post(recipient_url(grant, action='abrir'), headers=bob).status_code == 200
    def unavailable(*args, **kwargs):
        raise RuntimeError('Synthetic audit unavailable')
    monkeypatch.setattr(service, 'audit', unavailable)
    response = receipts.client.post(recipient_url(grant), headers=bob)
    assert response.status_code == 503 and 'receipt_total' not in response.text and '262.20' not in response.text


def test_disabled_outside_disposable_runtime_and_matching_pdf_only(receipts, monkeypatch):
    content = sample_pdf()
    pilot(monkeypatch, content)
    body = create_fictional_draft(receipts, content)
    confirm_fictional_draft(receipts, body)
    grant = {'grant_id': str(uuid.uuid4()), 'recipient_id': 'bob'}
    alice = headers('alice', 'RESIDENTE')
    monkeypatch.setenv('APP_ENV', 'development')
    assert receipts.client.post(issue_url(body), headers=alice, json=grant).status_code == 404
    pilot(monkeypatch, content+b'not-the-approved-pdf')
    assert receipts.client.post(issue_url(body), headers=alice, json=grant).status_code == 404
    assert receipts.db.query(ServiceReceiptAmountGrant).count() == 0
