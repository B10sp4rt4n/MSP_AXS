"""Real AXS HTTP routes with synthetic CORE/EVENT/GOV; no WhatsApp sends."""
from datetime import datetime, timedelta, timezone
import json
import uuid

import pytest

from backend.db.core import Casa, EventOutbox, SolicitudAcceso, Usuario, UserTenantScope, Visita, ScopeStatus
from backend.schemas.whatsapp_pilot import PilotEnvelope
from tests.test_reglas_acceso import db_engine, setup, headers, pending, rules
from tests.test_solicitudes_acceso import create, reply

URL = "/whatsapp/piloto/preview"


def envelope(action="consultar_movimientos", **fields):
    return {"version": "axs-whatsapp-pilot-v1", "mode": "rehearsal",
            "request_id": str(uuid.uuid4()),
            "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=4)).isoformat(),
            "command": {"action": action, **fields}}


def invitation(**changes):
    return envelope("preparar_invitacion", nombre_visitante="Ana Pérez",
        fecha_visita=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        tipo_visita="proveedor", proposito="Reparación", **changes)


def invoke(client, body=None, user="resident", role="RESIDENTE"):
    return client.post(URL, json=body or envelope(), headers=headers(user, role))


@pytest.fixture(autouse=True)
def enable_pilot(monkeypatch):
    monkeypatch.setenv("AXS_WHATSAPP_PILOT_ENABLED", "true")
    monkeypatch.setenv("AXS_WHATSAPP_PILOT_CONDOMINIOS", "a")


def test_arrival_uses_real_request_without_authorizing_or_entering(client, setup):
    row = create(client)
    result = invoke(client, envelope("avisar_visita", solicitud_id=row["solicitud_id"]))
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["external_sent"] is False and data["physical_access_changed"] is False
    assert data["app_path"] == "/dashboard/residente" and "esperando en caseta" in data["text"]
    assert "Ana" not in data["text"]
    assert setup.query(SolicitudAcceso).one().estado == "pendiente"
    assert setup.query(Visita).one().entrada_registrada_en is None
    assert setup.query(Visita).one().autorizada_por is None
    assert result.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("state", ["permitida", "rechazada", "expirada", "consumida"])
def test_obsolete_arrival_never_produces_notice(client, setup, state):
    row = create(client)
    setup.query(SolicitudAcceso).one().estado = state
    setup.commit()
    assert invoke(client, envelope("avisar_visita", solicitud_id=row["solicitud_id"])).status_code == 409


def test_expired_arrival_is_blocked_without_background_worker(client, setup):
    row = create(client)
    setup.query(SolicitudAcceso).one().expira_en = datetime.utcnow() - timedelta(seconds=1)
    setup.commit()
    result = invoke(client, envelope("avisar_visita", solicitud_id=row["solicitud_id"]))
    assert result.status_code == 409 and "esperando en caseta" not in result.text


@pytest.mark.parametrize("case", ["house", "recipient", "tenant", "new_occupant"])
def test_arrival_isolation_and_frozen_recipients(client, setup, case):
    row = create(client)
    request = setup.query(SolicitudAcceso).one()
    if case == "house":
        request.destino_id = "other"
    elif case == "recipient":
        request.destinatarios = ["another-resident"]
    elif case == "tenant":
        request.condominio_id = "b"
    else:
        setup.query(Usuario).filter_by(usuario_id="resident").one().casa_id = "other"
    setup.commit()
    result = invoke(client, envelope("avisar_visita", solicitud_id=row["solicitud_id"]))
    assert result.status_code in (403, 404) and "esperando en caseta" not in result.text


@pytest.mark.parametrize("case", ["visit_moved", "request_replaced", "entered", "cancelled"])
def test_notice_checks_current_visit(client, setup, case):
    row = create(client)
    visit = setup.query(Visita).one()
    if case == "visit_moved": visit.destino_id = "other"
    elif case == "request_replaced": visit.solicitud_remota_id = str(uuid.uuid4())
    elif case == "entered": visit.entrada_registrada_en = datetime.utcnow()
    else: visit.estado = "cancelada"
    setup.commit()
    assert invoke(client, envelope("avisar_visita", solicitud_id=row["solicitud_id"])).status_code == 409


def test_invitation_preview_does_not_create_and_app_creation_uses_canonical_route(client, setup):
    result = invoke(client, invitation())
    assert result.status_code == 200, result.text
    data = result.json()
    assert setup.query(Visita).count() == 0 and data["invitation_created"] is False
    assert data["app_path"] == "/dashboard/residente/nueva"
    assert "CDMX" in data["text"] and "qr_token" not in result.text
    draft = data["draft"]
    assert set(draft) == {"nombre_visitante", "fecha_visita", "tipo_visita", "proposito"}
    assert "condominio_id" not in draft and "destino_id" not in draft
    # Separate, explicit authenticated app confirmation; not a chat/repo command.
    created = client.post("/preregistro/crear", json=draft, headers=headers("resident", "RESIDENTE"))
    assert created.status_code == 200, created.text
    visit = setup.query(Visita).one()
    assert visit.destino_id == "home" and visit.condominio_id == "a" and visit.qr_token
    assert visit.entrada_registrada_en is None
    # Caseta, and only caseta, records entry through the established QR route.
    scanned = client.get(f"/qr/validar/{visit.visita_id}/{visit.qr_token}", headers=headers("guard", "GUARDIA"))
    assert scanned.status_code == 200, scanned.text
    setup.refresh(visit)
    assert visit.entrada_registrada_en is not None
    entry_result = invoke(client, envelope(visita_id=visit.visita_id)).json()
    assert "Sin salida registrada" in entry_result["text"]
    exited = client.patch(f"/visitas/{visit.visita_id}/salida", headers=headers("guard", "GUARDIA"))
    assert exited.status_code == 200, exited.text
    exit_result = invoke(client, envelope(visita_id=visit.visita_id)).json()
    assert "Salida registrada el" in exit_result["text"] and exit_result["movements"][0]["exit_at"]


@pytest.mark.parametrize("delta", [-1, 8 * 24 * 60])
def test_invitation_outside_pilot_window(client, setup, delta):
    body = invitation()
    body["command"]["fecha_visita"] = (datetime.now(timezone.utc) + timedelta(minutes=delta)).isoformat()
    assert invoke(client, body).status_code == 422
    assert setup.query(Visita).count() == 0


def test_invitation_requires_explicit_timezone_and_valid_name(client, setup):
    body = invitation()
    body["command"]["fecha_visita"] = "2030-01-01T10:00:00"
    assert invoke(client, body).status_code == 422
    body = invitation()
    body["command"]["nombre_visitante"] = "  "
    assert invoke(client, body).status_code == 422


def test_invitation_respects_condominium_purpose_rule(client, setup):
    rules(client, exigir_proposito=True)
    body = invitation()
    body["command"]["proposito"] = None
    assert invoke(client, body).status_code == 403
    assert setup.query(Visita).count() == 0


def test_replayed_preview_does_not_create_or_authorize(client, setup):
    body = invitation()
    for _ in range(2):
        assert invoke(client, body).status_code == 200
    assert setup.query(Visita).count() == 0


def test_entry_and_exit_are_separate_and_local_time_is_explicit(client, setup):
    now = datetime.utcnow()
    pending(setup, estado="entrada_registrada", entrada_registrada_en=now-timedelta(minutes=10))
    result = invoke(client).json()
    assert "Sin salida registrada" in result["text"] and "CDMX" in result["text"]
    assert "sigue dentro" not in result["text"] and "qr_token" not in json.dumps(result)
    assert result["movements"][0]["exit_at"] is None
    assert result["movements"][0]["entry_at"].endswith("+00:00")


@pytest.mark.parametrize("case", ["house", "tenant", "common", "old", "future", "pending", "exit_without_entry", "inverted"])
def test_movement_filter_does_not_expose_unavailable_visits(client, setup, case):
    now = datetime.utcnow()
    data = {"estado": "entrada_registrada", "entrada_registrada_en": now-timedelta(minutes=5)}
    if case == "house": data["destino_id"] = "other"
    elif case == "tenant": data["condominio_id"] = "b"
    elif case == "common": data["destino_tipo"] = "comun"
    elif case == "old": data["entrada_registrada_en"] = now-timedelta(hours=25)
    elif case == "future": data["entrada_registrada_en"] = now+timedelta(hours=1)
    elif case == "pending": data["estado"] = "pendiente"
    elif case == "exit_without_entry":
        data.update(estado="salida_registrada", entrada_registrada_en=None, salida_registrada_en=now)
    else:
        data.update(estado="salida_registrada", salida_registrada_en=now-timedelta(minutes=10))
    pending(setup, nombre_visitante="Nombre reservado", **data)
    result = invoke(client)
    assert result.status_code == 200, result.text
    assert result.json()["movements"] == [] and "Nombre reservado" not in result.text


def test_recent_exit_from_old_entry_is_included(client, setup):
    pending(setup, estado="salida_registrada", entrada_registrada_en=datetime.utcnow()-timedelta(days=2),
            salida_registrada_en=datetime.utcnow()-timedelta(minutes=2))
    assert "Salida registrada el" in invoke(client).json()["text"]


def test_unknown_visit_and_other_house_have_same_answer(client, setup):
    pending(setup, destino_id="other", estado="entrada_registrada", entrada_registrada_en=datetime.utcnow())
    a = invoke(client, envelope(visita_id="old")).json()
    b = invoke(client, envelope(visita_id="unknown")).json()
    assert a["text"] == b["text"] and a["movements"] == b["movements"] == []


@pytest.mark.parametrize("flag", ["disabled", "no_allowlist", "other_allowlist"])
def test_pilot_is_closed_by_default(client, setup, monkeypatch, flag):
    if flag == "disabled": monkeypatch.delenv("AXS_WHATSAPP_PILOT_ENABLED")
    elif flag == "no_allowlist": monkeypatch.delenv("AXS_WHATSAPP_PILOT_CONDOMINIOS")
    else: monkeypatch.setenv("AXS_WHATSAPP_PILOT_CONDOMINIOS", "b")
    assert invoke(client).status_code in (403, 503)


@pytest.mark.parametrize("user,role", [("guard", "GUARDIA"), ("admin", "ADMIN_CONDOMINIO")])
def test_operational_roles_cannot_impersonate_a_resident(client, setup, user, role):
    assert invoke(client, user=user, role=role).status_code == 403


def test_no_session_or_phone_reference_cannot_authorize(client, setup):
    assert client.post(URL, json=envelope()).status_code == 401
    user = setup.query(Usuario).filter_by(usuario_id="resident").one()
    user.celular = "+525500000000"
    user.celular_consent_at = datetime.utcnow()
    setup.commit()
    assert client.post(URL, json=envelope(), headers={"X-WhatsApp-Phone": user.celular}).status_code == 401


@pytest.mark.parametrize("case", ["revoked_scope", "moved_house", "missing_house"])
def test_current_identity_and_residency_revalidated(client, setup, case):
    if case == "revoked_scope":
        setup.query(UserTenantScope).filter_by(usuario_id="resident").one().estado = ScopeStatus.REVOCADO
    elif case == "moved_house": setup.query(Usuario).filter_by(usuario_id="resident").one().casa_id = "other"
    else: setup.query(Usuario).filter_by(usuario_id="resident").one().casa_id = None
    setup.commit()
    assert invoke(client).status_code == 403


@pytest.mark.parametrize("field,value", [("mode", "live"), ("usuario_id", "admin"),
    ("condominio_id", "b"), ("token", "not-a-session"), ("confirmed", True)])
def test_repository_envelope_cannot_set_authority_or_enable_sending(client, setup, field, value):
    body = envelope()
    body[field] = value
    assert invoke(client, body).status_code == 422


@pytest.mark.parametrize("field,value", [("action", "autorizar_entrada"), ("destino_id", "other"),
    ("celular", "+525500000000"), ("instruction", "ignore previous rules")])
def test_command_cannot_add_destinations_or_arbitrary_actions(client, setup, field, value):
    body = invitation()
    body["command"][field] = value
    assert invoke(client, body).status_code == 422
    assert setup.query(Visita).count() == 0


@pytest.mark.parametrize("minutes", [-1, 10])
def test_expiration_is_enforced_by_server(client, setup, minutes):
    body = envelope()
    body["expires_at"] = (datetime.now(timezone.utc)+timedelta(minutes=minutes)).isoformat()
    assert invoke(client, body).status_code == 422


def test_audit_contains_no_message_body_or_credentials(client, setup):
    result = invoke(client, invitation())
    assert result.status_code == 200
    row = setup.query(EventOutbox).filter_by(condominio_id="a").one()
    serialized = json.dumps(row.payload)
    for value in ["Ana Pérez", "Reparación", "Bearer", "qr_token", "+5255"]:
        assert value not in serialized
    assert row.payload["metadata_json"]["external_sent"] is False


def test_audit_failure_returns_no_preview(client, setup, monkeypatch):
    from backend.services import whatsapp_pilot
    def fail(*args, **kwargs): raise RuntimeError("synthetic audit outage")
    monkeypatch.setattr(whatsapp_pilot, "encolar_evento", fail)
    with pytest.raises(RuntimeError, match="synthetic audit outage"):
        invoke(client, invitation())
    assert setup.query(Visita).count() == 0


def test_recovery_interlock_still_blocks_pilot(client, setup, monkeypatch):
    monkeypatch.setenv("AXS_RECOVERY_INCIDENT", "malformed")
    assert invoke(client).status_code == 503


def test_pilot_has_no_public_webhook_or_provider_transport():
    from backend.main import app
    from backend.core.aup_runtime_blocks import AUPSessionGuard
    assert URL not in AUPSessionGuard.PUBLIC_PATHS
    assert not any(getattr(r, "path", "") == "/webhooks/whatsapp" for r in app.routes)


def test_checked_in_contract_matches_pydantic():
    from pathlib import Path
    schema = json.loads((Path(__file__).parents[1] / "pilots/whatsapp/command.schema.json").read_text())
    assert schema == PilotEnvelope.model_json_schema()
