import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from backend.db.core import Casa, Condominio, Usuario, UserTenantScope, ScopeStatus, AccessLevel, Visita, EventOutbox
from backend.db.core import WebPushSubscription, WebPushDelivery
from backend.core.auth.jwt import create_access_token
from backend.services import webpush_notifications as push


@pytest.fixture
def pilot(monkeypatch, db_session, condominio_base):
    for key, value in {
        "AXS_WEB_PUSH_ENABLED": "true", "AXS_WEB_PUSH_CONDOMINIOS": condominio_base.condominio_id,
        "AXS_WEB_PUSH_VAPID_PUBLIC_KEY": "synthetic-public", "AXS_WEB_PUSH_VAPID_PRIVATE_KEY": "synthetic-private",
        "AXS_WEB_PUSH_VAPID_SUBJECT": "mailto:test@example.com",
    }.items():
        monkeypatch.setenv(key, value)
    house = Casa(casa_id="push-house", condominio_id=condominio_base.condominio_id, numero="101")
    user = Usuario(usuario_id="push-resident", email="push@example.test", nombre="Synthetic Resident", rol="RESIDENTE",
                   condominio_id=condominio_base.condominio_id, casa_id=house.casa_id, casa_unidad=house.numero)
    db_session.add_all([house, user])
    db_session.flush()
    scope = UserTenantScope(usuario_id=user.usuario_id, tenant_id=user.condominio_id,
                            access_level=AccessLevel.RESIDENTE, estado=ScopeStatus.ACTIVO)
    db_session.add(scope)
    db_session.commit()
    key = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    encode = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode()
    subscription = {"endpoint": "https://fcm.googleapis.com/fcm/send/synthetic-device", "keys": {"p256dh": encode(key), "auth": encode(b"a" * 16)}}
    headers = {"Authorization": "Bearer " + create_access_token(user.usuario_id, user.rol)}
    return SimpleNamespace(user=user, scope=scope, house=house, subscription=subscription, headers=headers)


def register(db, pilot, *, include_name=False):
    push.authorized_resident(db, pilot.user)
    push.subscribe(db, pilot.user, pilot.subscription, include_name)
    return db.query(WebPushSubscription).one()


def movement(db, pilot, *, exit=False, stamp=None):
    now = stamp or datetime.utcnow()
    visit = Visita(visita_id="push-visit", condominio_id=pilot.user.condominio_id, casa_unidad="101",
                   destino_id=pilot.house.casa_id, destino_tipo="vivienda", nombre_visitante="Synthetic Visitor",
                   tipo_visita="eventual", estado="salida_registrada" if exit else "entrada_registrada",
                   entrada_registrada_en=now - timedelta(minutes=1) if exit else now,
                   salida_registrada_en=now if exit else None)
    db.add(visit); db.flush()
    push.enqueue_movement(db, visit); db.commit()
    return visit


def test_opt_in_and_owner_only_endpoints(client, db_session, pilot):
    config = client.get("/notificaciones/configuracion", headers=pilot.headers)
    assert config.json() == {"enabled": True, "public_key": "synthetic-public"}
    body = {"subscription": pilot.subscription, "include_name": True}
    assert client.post("/notificaciones/suscripciones", json=body, headers=pilot.headers).status_code == 422
    response = client.post("/notificaciones/suscripciones", json={**body, "consent": True}, headers=pilot.headers)
    assert response.status_code == 200, response.text
    assert response.json()["active"] is True
    assert db_session.query(EventOutbox).filter(EventOutbox.payload["entidad"].as_string() == "webpush").count() == 1
    assert client.post("/notificaciones/estado", json={"endpoint": pilot.subscription["endpoint"]}, headers=pilot.headers).json() == {"active": True, "include_name": True}
    other = Usuario(usuario_id="push-other", email="other@example.test", rol="RESIDENTE", condominio_id=pilot.user.condominio_id, casa_id=pilot.house.casa_id)
    db_session.add(other); db_session.commit()
    headers = {"Authorization": "Bearer " + create_access_token(other.usuario_id, other.rol)}
    client.post("/notificaciones/desactivar", json={"endpoint": pilot.subscription["endpoint"]}, headers=headers)
    assert db_session.query(WebPushSubscription).one().enabled
    client.post("/notificaciones/desactivar", json={"endpoint": pilot.subscription["endpoint"]}, headers=pilot.headers)
    assert not db_session.query(WebPushSubscription).one().enabled


@pytest.mark.parametrize("endpoint", ["http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://web.push.apple.com.attacker.test/x", "https://fcm.googleapis.com:8443/x", "https://user:pass@fcm.googleapis.com/x"])
def test_untrusted_push_endpoints_are_rejected(pilot, endpoint):
    with pytest.raises(HTTPException) as error:
        push.validate_subscription({**pilot.subscription, "endpoint": endpoint})
    assert error.value.status_code == 422


@pytest.mark.parametrize("endpoint", ["https://web.push.apple.com/a", "https://updates.push.services.mozilla.com/a", "https://wns.notify.windows.com/a"])
def test_browser_push_providers_are_allowed(pilot, endpoint):
    assert push.validate_subscription({**pilot.subscription, "endpoint": endpoint})["endpoint"] == endpoint


def test_manual_and_qr_movements_are_queued_once_per_device(db_session, pilot):
    register(db_session, pilot)
    visit = movement(db_session, pilot)
    push.enqueue_movement(db_session, visit); db_session.commit()
    assert db_session.query(WebPushDelivery).count() == 1
    visit.estado, visit.salida_registrada_en = "salida_registrada", datetime.utcnow()
    push.enqueue_movement(db_session, visit); db_session.commit()
    assert {r.movimiento for r in db_session.query(WebPushDelivery)} == {"entrada", "salida"}
    sent = []
    assert push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a)) == 2
    assert push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a)) == 0
    assert len(sent) == 2
    assert all("Synthetic Visitor" not in args[1]["body"] for args in sent)


def test_retry_keeps_id_and_uses_current_name_preference(db_session, pilot):
    sub = register(db_session, pilot)
    movement(db_session, pilot)
    attempts = []
    def fail(*args):
        attempts.append(args)
        raise TimeoutError("private endpoint and secret must not be logged")
    now = datetime.utcnow()
    push.deliver_pending(db_session, pilot.user.condominio_id, sender=fail, now=now)
    row = db_session.query(WebPushDelivery).one()
    assert row.status == "pending" and row.attempts == 1 and row.last_error == "TimeoutError"
    sub.include_name = True; db_session.commit()
    push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: attempts.append(a), now=now + timedelta(seconds=16))
    assert attempts[0][1]["event_id"] == attempts[1][1]["event_id"]
    assert "Synthetic Visitor" in attempts[1][1]["body"]
    assert row.status == "accepted"


@pytest.mark.parametrize("change", ["scope", "house", "role", "device", "rebind", "visit"])
def test_reauthorize_before_every_attempt(db_session, pilot, change):
    sub = register(db_session, pilot); visit = movement(db_session, pilot)
    if change == "scope": pilot.scope.estado = ScopeStatus.REVOCADO
    elif change == "house": pilot.user.casa_id = "another-house"
    elif change == "role": pilot.user.rol = "GUARDIA"
    elif change == "device": sub.enabled = False
    elif change == "rebind": sub.subscribed_at = datetime.utcnow()
    elif change == "visit": visit.destino_id = "another-house"
    db_session.commit()
    sent = []
    push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a))
    assert not sent and db_session.query(WebPushDelivery).one().status == "revoked"


def test_provider_410_revokes_device(db_session, pilot):
    register(db_session, pilot); movement(db_session, pilot)
    class Gone(Exception):
        response = SimpleNamespace(status_code=410)
    def gone(*args): raise Gone()
    push.deliver_pending(db_session, pilot.user.condominio_id, sender=gone)
    assert not db_session.query(WebPushSubscription).one().enabled
    assert db_session.query(WebPushDelivery).one().status == "revoked"


def test_expiration_and_tenant_allowlist(db_session, pilot, monkeypatch):
    register(db_session, pilot); movement(db_session, pilot)
    sent = []
    push.deliver_pending(db_session, "another-tenant", sender=lambda *a: sent.append(a))
    push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a), now=datetime.utcnow() + timedelta(minutes=11))
    assert not sent and db_session.query(WebPushDelivery).one().status == "expired"
    monkeypatch.delenv("AXS_WEB_PUSH_ENABLED")
    assert not push.enabled(pilot.user.condominio_id)


def test_queue_rollback_does_not_leave_phantom_notifications(db_session, pilot):
    register(db_session, pilot)
    visit = Visita(visita_id="rolled-back", condominio_id=pilot.user.condominio_id, casa_unidad="101", destino_id=pilot.house.casa_id,
                   destino_tipo="vivienda", nombre_visitante="Test", estado="entrada_registrada", entrada_registrada_en=datetime.utcnow())
    db_session.add(visit); db_session.flush(); push.enqueue_movement(db_session, visit); db_session.rollback()
    assert db_session.query(WebPushDelivery).count() == 0


def test_queue_failure_does_not_break_access(db_session, pilot, monkeypatch):
    from backend.services.event_outbox import encolar_visita, contexto_evento
    def fail(*args): raise RuntimeError("synthetic failure")
    monkeypatch.setattr(push, "enqueue_movement", fail)
    visit = Visita(visita_id="access-survives", condominio_id=pilot.user.condominio_id, casa_unidad="101", nombre_visitante="Test", estado="entrada_registrada", entrada_registrada_en=datetime.utcnow())
    db_session.add(visit); db_session.flush()
    encolar_visita(db_session, visit, contexto_evento(pilot.user, "synthetic-token"))
    db_session.commit()
    assert db_session.query(Visita).filter_by(visita_id="access-survives").one()
    assert db_session.query(EventOutbox).count() == 1


def test_other_house_and_new_devices_do_not_receive_past_movements(db_session, pilot):
    register(db_session, pilot)
    row = db_session.query(WebPushSubscription).one()
    row.casa_id = "another-house"; db_session.commit()
    visit = movement(db_session, pilot)
    assert db_session.query(WebPushDelivery).count() == 0
    row.casa_id = pilot.house.casa_id
    row.subscribed_at = datetime.utcnow(); db_session.commit()
    push.enqueue_movement(db_session, visit); db_session.commit()
    assert db_session.query(WebPushDelivery).count() == 0


def test_disabled_devices_cannot_bypass_device_limit(db_session, pilot):
    original = register(db_session, pilot)
    original.enabled = False; db_session.commit()
    for number in range(5):
        subscription = {**pilot.subscription, "endpoint": pilot.subscription["endpoint"] + str(number)}
        push.subscribe(db_session, pilot.user, subscription, False)
    with pytest.raises(HTTPException) as error:
        push.subscribe(db_session, pilot.user, pilot.subscription, False)
    assert error.value.status_code == 409


def test_audit_hook_enqueues_committed_manual_movement(db_session, pilot):
    from backend.services.visita_service import crear_visita
    from backend.services.event_outbox import contexto_evento
    register(db_session, pilot)
    visit = crear_visita(db_session, SimpleNamespace(nombre_visitante="Without preregistration",tipo_visita="eventual",vigencia=None),
        pilot.user.condominio_id, "101", entrada_inmediata=True,
        destino={"destino_id":pilot.house.casa_id,"destino_tipo":"vivienda","destino_motivo":None},
        auditoria=contexto_evento(pilot.user,"synthetic"))
    assert visit.entrada_registrada_en
    assert db_session.query(WebPushDelivery).filter_by(visita_id=visit.visita_id).count() == 1


def test_house_allowlist_blocks_activation_and_pending_deliveries(client, db_session, pilot, monkeypatch):
    register(db_session, pilot); movement(db_session, pilot)
    monkeypatch.setenv("AXS_WEB_PUSH_CASAS", "another-house")
    assert client.get("/notificaciones/configuracion",headers=pilot.headers).json()["enabled"] is False
    response=client.post("/notificaciones/suscripciones",headers=pilot.headers,json={"subscription":pilot.subscription,"consent":True})
    assert response.status_code == 409
    sent=[]
    push.deliver_pending(db_session,pilot.user.condominio_id,sender=lambda *args:sent.append(args))
    assert not sent and db_session.query(WebPushDelivery).one().status == "revoked"
    monkeypatch.setenv("AXS_WEB_PUSH_CASAS",pilot.house.casa_id)
    assert client.get("/notificaciones/configuracion",headers=pilot.headers).json()["enabled"] is True


@pytest.fixture
def live_pilot(pilot, monkeypatch):
    from backend.services import resident_live_history as live
    monkeypatch.setenv("AXS_RESIDENT_LIVE_HISTORY_ENABLED", "true")
    monkeypatch.setattr(live, "RESIDENT", pilot.user.usuario_id)
    monkeypatch.setattr(live, "TENANT", pilot.user.condominio_id)
    monkeypatch.setattr(live, "HOUSE", pilot.house.casa_id)
    pilot.user.casa_unidad = "Pensamientos 36"
    return live


def remote_visit(pilot, *, stamp=None):
    now = stamp or datetime.utcnow()
    return SimpleNamespace(visita_id="remote-visit", condominio_id=pilot.user.condominio_id,
        destino_id=pilot.house.casa_id, destino_tipo="vivienda", casa_unidad="Pensamientos 36",
        nombre_visitante="Caseta operativa", tipo_visita="eventual", estado="salida_registrada",
        vigencia=now + timedelta(days=1), qr_token=None, qr_vigencia=None, created_at=now,
        entrada_registrada_en=now, salida_registrada_en=now + timedelta(seconds=1))


def test_live_history_endpoint_reads_caseta_without_copying_visits(client, db_session, pilot, live_pilot, monkeypatch):
    monkeypatch.setattr(live_pilot, "read_source", lambda: [remote_visit(pilot)])
    response = client.get(f"/visitas/movimientos-residente/{pilot.user.condominio_id}", headers=pilot.headers)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers.get("cache-control", "")
    assert response.json()[0]["nombre_visitante"] == "Caseta operativa"
    assert response.json()[0]["entrada_registrada_en"].endswith("Z")
    assert db_session.query(Visita).count() == 0
    db_session.add(Condominio(condominio_id="other-household", nombre="Other", msp_id=pilot.user.msp_id))
    db_session.commit()
    assert client.get("/visitas/movimientos-residente/other-household", headers=pilot.headers).status_code == 403


def test_resumen_de_caseta_respeta_el_cambio_de_dia_en_mexico(client, db_session, pilot, live_pilot, monkeypatch):
    from backend.services import visita_service

    ahora = datetime(2026, 12, 12, 6, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(visita_service, "utc_now", lambda: ahora)
    cruce = remote_visit(pilot, stamp=datetime(2026, 12, 12, 5, 59, 59))
    abierta = SimpleNamespace(**vars(cruce))
    abierta.nombre_visitante = "Visita de ayer"
    abierta.entrada_registrada_en = datetime(2026, 12, 12, 5, 30)
    abierta.salida_registrada_en = None
    abierta.estado = "entrada_registrada"
    monkeypatch.setattr(live_pilot, "read_source", lambda: [abierta, cruce])

    url = f"/visitas/movimientos-residente/{pilot.user.condominio_id}?resumen=true"
    response = client.get(url, headers=pilot.headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {
        "dentro": 1, "entradas_hoy": 0, "salidas_hoy": 1, "revisar": 0,
        "ultimo": {"tipo": "Salida", "nombre_visitante": "Caseta operativa", "fecha": "2026-12-12T06:00:00Z"},
    }
    pilot.scope.estado = ScopeStatus.REVOCADO
    db_session.commit()
    assert client.get(url, headers=pilot.headers).status_code == 403


def test_resumen_local_restringe_vivienda_y_conserva_alerta_horaria(client, db_session, pilot, monkeypatch):
    from backend.services import visita_service

    ahora = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)
    monkeypatch.setattr(visita_service, "utc_now", lambda: ahora)
    for visita_id, vivienda, entrada in [
        ("own", pilot.house.numero, datetime(2026, 12, 12, 17)),
        ("future", pilot.house.numero, datetime(2026, 12, 12, 19)),
        ("neighbor", "102", datetime(2026, 12, 12, 17, 30)),
    ]:
        db_session.add(Visita(
            visita_id=visita_id, condominio_id=pilot.user.condominio_id, casa_unidad=vivienda,
            nombre_visitante=visita_id, tipo_visita="eventual",
            estado="entrada_registrada", entrada_registrada_en=entrada,
        ))
    db_session.commit()
    response = client.get(
        f"/visitas/movimientos-residente/{pilot.user.condominio_id}?resumen=true", headers=pilot.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "dentro": 1, "entradas_hoy": 1, "salidas_hoy": 0, "revisar": 1,
        "ultimo": {"tipo": "Entrada", "nombre_visitante": "own", "fecha": "2026-12-12T17:00:00Z"},
    }


@pytest.mark.parametrize("query", ["", "?resumen=true"])
def test_live_source_failure_is_not_an_empty_history(client, pilot, live_pilot, monkeypatch, query):
    def unavailable(): raise TimeoutError("private source details")
    monkeypatch.setattr(live_pilot, "read_source", unavailable)
    response = client.get(f"/visitas/movimientos-residente/{pilot.user.condominio_id}{query}", headers=pilot.headers)
    assert response.status_code == 503
    assert "private source" not in response.text


def test_live_binding_is_exact_and_requires_local_scope(db_session, pilot, live_pilot, monkeypatch):
    monkeypatch.setattr(live_pilot, "read_source", lambda: [remote_visit(pilot)])
    assert live_pilot.selected(pilot.user)
    for field, value in [("usuario_id", "other"), ("rol", "GUARDIA"), ("condominio_id", "other"),
                         ("casa_id", "other"), ("casa_unidad", "other")]:
        original = getattr(pilot.user, field)
        setattr(pilot.user, field, value)
        assert not live_pilot.selected(pilot.user)
        setattr(pilot.user, field, original)
    pilot.scope.estado = ScopeStatus.REVOCADO
    db_session.commit()
    with pytest.raises(HTTPException) as error:
        live_pilot.history(db_session, pilot.user)
    assert error.value.status_code == 403


def test_live_polling_sends_both_movements_once_without_a_local_visit(db_session, pilot, live_pilot, monkeypatch):
    register(db_session, pilot, include_name=True)
    visit = remote_visit(pilot)
    monkeypatch.setattr(live_pilot, "read_source", lambda: [visit])
    live_pilot.enqueue_recent(db_session)
    live_pilot.enqueue_recent(db_session)
    assert db_session.query(Visita).count() == 0
    assert db_session.query(WebPushDelivery).count() == 2
    sent = []
    assert push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a)) == 2
    live_pilot.enqueue_recent(db_session)
    assert push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a)) == 0
    assert len(sent) == 2 and all("Caseta operativa" in args[1]["body"] for args in sent)


def test_live_history_does_not_replay_old_notifications(db_session, pilot, live_pilot, monkeypatch):
    register(db_session, pilot)
    monkeypatch.setattr(live_pilot, "read_source", lambda: [remote_visit(pilot, stamp=datetime.utcnow()-timedelta(days=1))])
    live_pilot.enqueue_recent(db_session)
    assert db_session.query(WebPushDelivery).count() == 0


def test_live_delivery_checks_production_authority_again(db_session, pilot, live_pilot, monkeypatch):
    register(db_session, pilot)
    monkeypatch.setattr(live_pilot, "read_source", lambda: [remote_visit(pilot)])
    live_pilot.enqueue_recent(db_session)
    def revoked(): raise HTTPException(403, "Vinculación revocada")
    monkeypatch.setattr(live_pilot, "read_source", revoked)
    sent = []
    push.deliver_pending(db_session, pilot.user.condominio_id, sender=lambda *a: sent.append(a))
    assert not sent
    assert all(row.status == "revoked" for row in db_session.query(WebPushDelivery))


def test_live_source_configuration_rejects_privileged_or_wrong_databases(monkeypatch, live_pilot):
    for url in ["postgresql+psycopg2://neondb_owner:synthetic@ep-rough-voice-b5vx4odv.neon.tech/neondb",
                "postgresql+psycopg2://axs_p36_history:synthetic@other-host.neon.tech/neondb",
                "postgresql+psycopg2://axs_p36_history:synthetic@ep-rough-voice-b5vx4odv.neon.tech/otherdb"]:
        monkeypatch.setenv("AXS_RESIDENT_HISTORY_DATABASE_URL", url)
        live_pilot.source_engine.cache_clear()
        with pytest.raises(RuntimeError): live_pilot.source_engine()
