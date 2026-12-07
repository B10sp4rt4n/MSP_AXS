"""CFE draft generation using synthetic PDFs; never add a residential fixture."""
import io
import uuid

from pypdf import PdfWriter
from reportlab.pdfgen import canvas

from backend.db.core import EventOutbox
from backend.db.core.service_document_models import ServiceBill, ServiceDocumentVersion, ServiceReceiptReading
from tests.test_reglas_acceso import headers
from tests.test_service_receipts import command, path, receipts, send


def sample_pdf():
    stream = io.BytesIO()
    doc = canvas.Canvas(stream)
    rows = (
        'Comision Federal de Electricidad',
        'Titular Persona Ficticia', 'Domicilio FICTICIO TRAZA PRIVADA',
        'TOTAL A PAGAR:', '$262', 'TARIFA:01NO. MEDIDOR:MEDIDOR-FICTICIO',
        'PERIODO FACTURADO:01 SEP 26-01 NOV 26', 'LIMITE DE PAGO:21 NOV 26',
        'CORTE A PARTIR:22 NOV 26', '1,220     1,020     200',
        'Basico    150   1.000    150.00', 'Intermedio   50   1.400    70.00',
        'Desglose del importe a pagar', 'Energia 220.00', 'IVA 16% 35.20',
        'Fac. del Periodo 255.20', 'DAP((2)) 6.75', 'Adeudo Anterior 123.25',
        'Su Pago -123.00', 'Total 262.20', 'Apoyo Gubernamental',
    )
    for index, row in enumerate(rows):
        doc.drawString(30, 790 - index * 17, row)
    doc.showPage()
    doc.drawString(30, 790, 'CONSUMO HISTORICO')
    doc.drawString(30, 765, 'del 01 JUL 26 al 01 SEP 26   220    $123.00    $123.00')
    doc.save()
    return stream.getvalue()


def save(data, **changes):
    body = command(period_start='2026-09-01', period_end='2026-11-01',
                   issued_on='2026-11-02', due_on='2026-11-21', amount='261.99', **changes)
    res = send(data, body, file=('fixture.pdf', sample_pdf(), 'application/pdf'))
    assert res.status_code == 200, res.text
    return body


def reading_path(body, **kw):
    return path(suffix=f'/{body["bill_id"]}/versiones/{body["operation_id"]}/lectura', **kw)


def test_draft_persists_once_without_duplicate_file_or_mutating_receipt(receipts, monkeypatch):
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    body = save(receipts)
    url = reading_path(body)
    alice = headers('alice', 'RESIDENTE')
    assert receipts.client.get(url, headers=alice).json() is None
    response = receipts.client.post(url, headers=alice)
    assert response.status_code == 200, response.text
    result = response.json()
    assert 'no-store' in response.headers['cache-control']
    assert result['period_matches_receipt'] is True
    assert result['status'] == 'pending_review' and result['source_version'] == 1
    d = result['data']
    assert (d['displayed_total'], d['charges']['total'], d['total_difference']) == ('262.00', '262.20', '0.20')
    assert d['previous_net_balance'] == '0.25' and d['consumption_kwh'] == 200
    assert d['history'][0]['kwh'] == 220
    assert 'FICTICIA' not in response.text and 'MEDIDOR' not in response.text
    assert receipts.client.post(url, headers=alice).json() == result
    assert receipts.client.get(url, headers=alice).json() == result
    assert receipts.db.query(ServiceReceiptReading).count() == 1
    assert receipts.db.query(ServiceDocumentVersion).count() == 1
    assert str(receipts.db.query(ServiceBill).one().amount) == '261.99'
    assert receipts.store.puts == receipts.store.reads == 1
    event = [e for e in receipts.db.query(EventOutbox).all() if e.payload['accion'] == 'document.reading.create']
    assert len(event) == 1 and '262.20' not in str(event[0].payload)


def test_disabled_and_other_resident_never_read_source(receipts, monkeypatch):
    monkeypatch.delenv('AXS_SERVICES_CFE_READING_ENABLED', raising=False)
    body = save(receipts)
    url = reading_path(body)
    assert receipts.client.post(url, headers=headers('alice','RESIDENTE')).status_code == 404
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    bob = headers('bob', 'RESIDENTE')
    assert receipts.client.get(reading_path(body, relationship='rel_bob'), headers=bob).status_code == 404
    assert receipts.client.post(reading_path(body, relationship='rel_bob'), headers=bob).status_code == 404
    assert receipts.store.reads == 0


def test_unreadable_pdf_does_not_create_draft(receipts, monkeypatch):
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    body = command()
    assert send(receipts, body).status_code == 200
    assert receipts.client.post(reading_path(body), headers=headers('alice','RESIDENTE')).status_code == 422
    assert receipts.db.query(ServiceReceiptReading).count() == 0


def test_replaced_version_is_not_current_and_never_reused(receipts, monkeypatch):
    monkeypatch.setenv('AXS_SERVICES_CFE_READING_ENABLED', 'true')
    body = save(receipts)
    alice = headers('alice','RESIDENTE')
    assert receipts.client.post(reading_path(body), headers=alice).status_code == 200
    change = {'operation_id': str(uuid.uuid4()), 'expected_version': 1}
    res = send(receipts, change, url=path(suffix=f'/{body["bill_id"]}/versiones'),
               file=('fixture.pdf', sample_pdf(), 'application/pdf'))
    assert res.status_code == 200, res.text
    assert receipts.client.get(reading_path(body), headers=alice).status_code == 404
    new = {**body, 'operation_id': change['operation_id']}
    assert receipts.client.get(reading_path(new), headers=alice).json() is None
