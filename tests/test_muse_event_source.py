"""Exercise the source with synthetic residents and the real AXS HTTP routes."""
from datetime import datetime, timedelta
import json

import pytest

from backend.db.core import (AccessLevel, Casa, EventOutbox, MuseBinding, MuseNotice,
                             ScopeStatus, UserTenantScope, Usuario, Visita)
from backend.services.muse_event_source import collect, configured_dispatch, configured_tenants, prepare_notice
from tests.test_reglas_acceso import db_engine, setup, headers, body
from tests.test_solicitudes_acceso import create, reply


def bind(db, *, binding_id="binding-a", resident="resident", home="home"):
    now = datetime.utcnow()
    row = MuseBinding(binding_id=binding_id, condominio_id="a", casa_id=home,
        usuario_id=resident, consented_at=now-timedelta(seconds=5),
        verified_at=now-timedelta(seconds=4), starts_at=now-timedelta(seconds=3),
        expires_at=now+timedelta(hours=47))
    db.add(row)
    db.commit()
    return row


def enable_names(monkeypatch):
    for key, value in {"AXS_MUSE_INCLUDE_VISITOR_NAME": "true",
        "AXS_MUSE_PUBLISH_TENANT": "a", "AXS_MUSE_PUBLISH_BINDING": "binding-a",
        "AXS_MUSE_PAIRING_USER": "resident", "AXS_MUSE_PAIRING_HOME": "home"}.items():
        monkeypatch.setenv(key, value)


def add_other_resident(db):
    db.add(Usuario(usuario_id="resident-b", email="b@example.test", rol="RESIDENTE",
        condominio_id="a", casa_id="other", casa_unidad="102"))
    db.flush()
    db.add(UserTenantScope(usuario_id="resident-b", tenant_id="a",
        access_level=AccessLevel.RESIDENTE, estado=ScopeStatus.ACTIVO))
    db.commit()


def enter(client, home):
    result = client.post("/visitas/entrada/a", json=body(destino_id=home),
                         headers=headers("guard", "GUARDIA"))
    assert result.status_code == 200, result.text
    return result.json()["visita_id"]


def test_entry_and_exit_are_queued_once_and_revalidated(client, setup):
    bind(setup)
    visit_id = enter(client, "home")
    exited = client.patch(f"/visitas/{visit_id}/salida", headers=headers("guard", "GUARDIA"))
    assert exited.status_code == 200, exited.text

    assert collect(setup, "a") == 2
    assert collect(setup, "a") == 0
    notices = setup.query(MuseNotice).order_by(MuseNotice.created_at, MuseNotice.notice_id).all()
    envelopes = [prepare_notice(setup, "a", notice.notice_id) for notice in notices]
    assert {envelope["type"] for envelope in envelopes} == {"entrada", "salida"}
    assert len({envelope["event_id"] for envelope in envelopes}) == 2
    assert all(envelope["business_actions_allowed"] is False for envelope in envelopes)
    # No names, residential identifiers, source-event IDs, or phone leave AXS.
    text = json.dumps(envelopes)
    assert all(secret not in text for secret in ["Test", "home", "resident", visit_id, "+52"])
    assert setup.query(EventOutbox).filter_by(condominio_id="a").count() == 2


def test_two_houses_and_wrong_tenant_do_not_cross(client, setup):
    bind(setup)
    add_other_resident(setup)
    bind(setup, binding_id="binding-b", resident="resident-b", home="other")
    own, other = enter(client, "home"), enter(client, "other")
    assert collect(setup, "a") == 2
    own_notice = setup.query(MuseNotice).filter_by(binding_id="binding-a").one()
    other_notice = setup.query(MuseNotice).filter_by(binding_id="binding-b").one()
    assert setup.get(EventOutbox, own_notice.event_uid).payload["entidad_id"] == own
    assert setup.get(EventOutbox, other_notice.event_uid).payload["entidad_id"] == other
    assert prepare_notice(setup, "b", own_notice.notice_id) is None


def test_qr_entry_is_reported_as_an_entry(client, setup):
    bind(setup)
    created = client.post("/preregistro/crear", json={
        "nombre_visitante": "Private", "tipo_visita": "proveedor"},
        headers=headers("resident", "RESIDENTE"))
    assert created.status_code == 200, created.text
    visit = created.json()
    token = setup.query(Visita).filter_by(visita_id=visit["visita_id"]).one().qr_token
    scanned = client.get(f'/qr/validar/{visit["visita_id"]}/{token}',
                         headers=headers("guard", "GUARDIA"))
    assert scanned.status_code == 200, scanned.text
    collect(setup, "a")
    envelopes = [prepare_notice(setup, "a", notice.notice_id)
                 for notice in setup.query(MuseNotice).all()]
    assert sum(item["type"] == "entrada" for item in envelopes) == 1
    assert "Private" not in json.dumps(envelopes)


def test_named_notices_distinguish_creation_qr_and_real_entry(client, setup, monkeypatch):
    enable_names(monkeypatch)
    bind(setup)
    created = client.post("/preregistro/crear", json={
        "nombre_visitante": "María Pérez", "tipo_visita": "proveedor"},
        headers=headers("resident", "RESIDENTE"))
    assert created.status_code == 200, created.text
    visit_id = created.json()["visita_id"]
    token = setup.query(Visita).filter_by(visita_id=visit_id).one().qr_token
    assert client.get(f"/qr/validar/{visit_id}/{token}",
        headers=headers("guard", "GUARDIA")).status_code == 200
    assert collect(setup, "a") == 3
    notices = setup.query(MuseNotice).order_by(MuseNotice.created_at).all()
    envelopes = [prepare_notice(setup, "a", row.notice_id) for row in notices]
    assert [item["type"] for item in envelopes] == ["registro", "qr", "entrada"]
    assert [item["message"].splitlines()[0] for item in envelopes] == [
        "AXS: Visita registrada.", "AXS: QR de visita generado.", "AXS: Entrada registrada."]
    assert all("Visita: María Pérez\n" in item["message"] for item in envelopes)
    assert all("(Ciudad de México)" in item["message"] for item in envelopes)
    serialized = json.dumps(envelopes, ensure_ascii=False)
    assert all(value not in serialized for value in (visit_id, token, '"home"', '"resident"'))


def test_named_notice_falls_back_safely_for_missing_or_untrusted_name():
    from types import SimpleNamespace
    from backend.services.muse_event_source import _named_message, _visitor_name
    assert _visitor_name(None) == "nombre no disponible"
    assert _visitor_name(" \u202e\n\t ") == "nombre no disponible"
    assert _visitor_name("  José\n  Muñoz <@123>  ") == "José Muñoz 123"
    assert _visitor_name("D’Angelo, Ana & Luis") == "D’Angelo, Ana & Luis"
    assert len(_visitor_name("a" * 100)) == 80
    message = _named_message("entrada", SimpleNamespace(nombre_visitante="Ana Ejemplo"),
        SimpleNamespace(created_at=datetime(2024, 1, 3, 18, 5, 28)))
    assert message == ("AXS: Entrada registrada.\nVisita: Ana Ejemplo\n"
        "Hora: 03/01/2024 12:05 (Ciudad de México).\nConsulta AXS para ver los detalles.")


def test_named_notices_do_not_cross_houses(client, setup, monkeypatch):
    enable_names(monkeypatch)
    bind(setup)
    add_other_resident(setup)
    bind(setup, binding_id="binding-b", resident="resident-b", home="other")
    first, second = enter(client, "home"), enter(client, "other")
    setup.query(Visita).filter_by(visita_id=first).one().nombre_visitante = "Nombre propio"
    setup.query(Visita).filter_by(visita_id=second).one().nombre_visitante = "Otra vivienda"
    setup.commit()
    assert collect(setup, "a") == 2
    own = setup.query(MuseNotice).filter_by(binding_id="binding-a").one()
    message = prepare_notice(setup, "a", own.notice_id)["message"]
    assert "Nombre propio" in message and "Otra vivienda" not in message
    other = setup.query(MuseNotice).filter_by(binding_id="binding-b").one()
    envelope = prepare_notice(setup, "a", other.notice_id)
    assert envelope["name_included"] is False and "Otra vivienda" not in envelope["message"]


def test_waiting_arrival_is_suppressed_if_resolved_before_publish(client, setup):
    bind(setup)
    request = create(client)
    assert collect(setup, "a") == 1
    notice = setup.query(MuseNotice).one()
    assert prepare_notice(setup, "a", notice.notice_id)["type"] == "solicitud"
    assert reply(client, request, "permitida").status_code == 200
    assert prepare_notice(setup, "a", notice.notice_id) is None


@pytest.mark.parametrize("change", ["binding_revoked", "scope_revoked", "moved", "expired"])
def test_queued_notice_is_blocked_after_revoke_move_or_expiry(client, setup, change):
    binding = bind(setup)
    enter(client, "home")
    assert collect(setup, "a") == 1
    notice = setup.query(MuseNotice).one()
    if change == "binding_revoked":
        binding.revoked_at = datetime.utcnow()
    elif change == "scope_revoked":
        setup.query(UserTenantScope).filter_by(usuario_id="resident").one().estado = ScopeStatus.REVOCADO
    elif change == "moved":
        setup.query(Usuario).filter_by(usuario_id="resident").one().casa_id = "other"
    else:
        binding.expires_at = datetime.utcnow() - timedelta(seconds=1)
    setup.commit()
    assert prepare_notice(setup, "a", notice.notice_id) is None
    assert collect(setup, "a") == 0


def test_unverified_or_overlong_binding_is_not_eligible(client, setup):
    binding = bind(setup)
    enter(client, "home")
    binding.verified_at = None
    # A malformed row cannot pass even if a caller constructs it in memory.
    assert collect(setup, "a") == 0
    setup.rollback()
    binding = setup.get(MuseBinding, "binding-a")
    binding.expires_at = binding.starts_at + timedelta(hours=49)
    assert collect(setup, "a") == 0


def test_events_before_consent_are_not_replayed(client, setup):
    enter(client, "home")
    binding = bind(setup)
    binding.starts_at = datetime.utcnow() + timedelta(seconds=1)
    binding.consented_at = binding.starts_at
    binding.verified_at = binding.starts_at
    binding.expires_at = binding.starts_at + timedelta(hours=47)
    setup.commit()
    assert collect(setup, "a", now=binding.starts_at+timedelta(seconds=1)) == 0


def test_altered_audit_event_is_not_exported(client, setup):
    bind(setup)
    enter(client, "home")
    audit = setup.query(EventOutbox).one()
    audit.payload = {**audit.payload, "hash_evento": "tampered"}
    setup.commit()
    assert collect(setup, "a") == 0


def test_capture_and_publication_are_closed_without_explicit_configuration(monkeypatch):
    monkeypatch.delenv("AXS_MUSE_SOURCE_ENABLED", raising=False)
    monkeypatch.delenv("AXS_MUSE_PUBLISH_ENABLED", raising=False)
    monkeypatch.setenv("AXS_MUSE_SOURCE_TENANTS", "a")
    assert configured_tenants() == ()
    assert configured_dispatch(("a",)) is None
    monkeypatch.setenv("AXS_MUSE_SOURCE_ENABLED", "true")
    monkeypatch.setenv("AXS_MUSE_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("AXS_MUSE_PUBLISH_TENANT", "b")
    monkeypatch.setenv("AXS_MUSE_PUBLISH_BINDING", "binding-b")
    assert configured_tenants() == ("a",)
    assert configured_dispatch(("a",)) is None


def test_repeated_scans_do_not_recheck_each_already_captured_event(client, setup, monkeypatch):
    from backend.services import muse_event_source as source
    bind(setup)
    for _ in range(4):
        enter(client, "home")
    assert collect(setup, "a") == 4
    calls = []
    original = source._active
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(source, "_active", counted)
    assert collect(setup, "a") == 0
    assert len(calls) == 1
