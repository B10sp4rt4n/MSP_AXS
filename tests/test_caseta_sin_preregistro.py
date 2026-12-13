"""HTTP completo con imágenes sintéticas y almacenamiento privado simulado."""
import uuid
import pytest
from backend.db.core import Visita, Evidencia, EventOutbox
from backend.services import identificacion_service
from tests.test_reglas_acceso import setup, headers, body, rules, pending
from tests.test_identificaciones import jpeg


@pytest.fixture
def store(monkeypatch):
    class Store:
        assets = {}
        calls = 0
        fail = False
        def put(self, key, data):
            if self.fail:
                raise RuntimeError("Synthetic storage outage")
            self.__class__.calls += 1
            self.assets[key] = data
        def delete(self, key):
            self.assets.pop(key, None)
    monkeypatch.setattr(identificacion_service, "PrivateIdentityStore", Store)
    return Store


def draft(**changes):
    return body(nombre_visitante="Persona Sintética", registro_id=str(uuid.uuid4()), **changes)


def capture(client, visit_id, *, capture_id=None, back=True):
    files = {"frente": ("frente.jpg", jpeg(), "image/jpeg")}
    if back:
        files["reverso"] = ("reverso.jpg", jpeg(color="red"), "image/jpeg")
    return client.post(f"/identificaciones/{visit_id}?condominio_id=a",
        headers=headers("guard", "GUARDIA"), files=files,
        data={"nombre": "Persona Sintética", "captura_id": capture_id or str(uuid.uuid4())})


def test_pending_photos_authorization_and_single_entry(client, setup, store):
    rules(client, exigir_autorizacion=True, exigir_identificacion_sin_preregistro=True)
    h = headers("guard", "GUARDIA")
    payload = draft()
    created = client.post("/visitas/pendiente/a", json=payload, headers=h)
    assert created.status_code == 200, created.text
    visit = created.json()
    vid = visit["visita_id"]
    assert visit["estado"] == "pendiente"
    assert visit["entrada_registrada_en"] is None and visit["autorizada_por"] is None
    assert visit["qr_token"] is None
    before = setup.query(EventOutbox).count()
    # A lost POST response can be retried without another visit or event.
    assert client.post("/visitas/pendiente/a", json=payload, headers=h).json()["visita_id"] == vid
    assert setup.query(Visita).count() == 1 and setup.query(EventOutbox).count() == before
    assert client.patch(f"/visitas/{vid}/entrada?condominio_id=a", headers=h).status_code == 403
    assert capture(client, vid, back=False).status_code == 422
    assert setup.query(Visita).one().entrada_registrada_en is None
    cid = str(uuid.uuid4())
    assert capture(client, vid, capture_id=cid).status_code == 200
    assert capture(client, vid, capture_id=cid).status_code == 200
    assert store.calls == 2
    # Capturing the identification does not authorize the visit.
    assert client.patch(f"/visitas/{vid}/entrada?condominio_id=a", headers=h).status_code == 403
    auth = client.patch(f"/visitas/{vid}/autorizar?condominio_id=a", json={}, headers=headers("resident", "RESIDENTE"))
    assert auth.status_code == 200, auth.text
    entered = client.patch(f"/visitas/{vid}/entrada?condominio_id=a", headers=h)
    assert entered.status_code == 200, entered.text
    timestamp = entered.json()["entrada_registrada_en"]
    assert client.patch(f"/visitas/{vid}/entrada?condominio_id=a", headers=h).status_code == 400
    assert client.get(f"/visitas/{vid}?condominio_id=a", headers=h).json()["entrada_registrada_en"] == timestamp
    assert setup.query(Evidencia).filter_by(visita_id=vid, categoria="identificacion").count() == 2


def test_failed_storage_keeps_pending_and_retry_reuses_visit(client, setup, store):
    rules(client, exigir_identificacion_sin_preregistro=True)
    h = headers("guard", "GUARDIA")
    payload = draft()
    vid = client.post("/visitas/pendiente/a", json=payload, headers=h).json()["visita_id"]
    store.fail = True
    cid = str(uuid.uuid4())
    assert capture(client, vid, capture_id=cid).status_code == 503
    assert client.patch(f"/visitas/{vid}/entrada?condominio_id=a", headers=h).status_code == 403
    store.fail = False
    assert capture(client, vid, capture_id=cid).status_code == 200
    assert client.patch(f"/visitas/{vid}/entrada?condominio_id=a", headers=h).status_code == 200
    assert client.post("/visitas/pendiente/a", json=payload, headers=h).json()["visita_id"] == vid
    assert setup.query(Visita).count() == 1


def test_rule_blocks_old_immediate_route_and_unlinks_client_claims(client, setup):
    rules(client, exigir_identificacion_sin_preregistro=True)
    h = headers("guard", "GUARDIA")
    assert client.post("/visitas/entrada/a", json=body(), headers=h).status_code == 403
    assert setup.query(Visita).count() == 0
    forged = draft(identificacion_guardada=True)
    assert client.post("/visitas/pendiente/a", json=forged, headers=h).status_code == 422


def test_replay_mismatch_and_existing_qr_cannot_be_replaced(client, setup):
    h = headers("guard", "GUARDIA")
    payload = draft()
    assert client.post("/visitas/pendiente/a", json=payload, headers=h).status_code == 200
    assert client.post("/visitas/pendiente/a", json={**payload, "proposito": "Changed"}, headers=h).status_code == 409
    assert client.post("/visitas/pendiente/a", json=draft(), headers=h).status_code == 409
    pending(setup, nombre_visitante="Nombre QR", qr_token="synthetic")
    assert client.post("/visitas/pendiente/a", json={**draft(), "nombre_visitante": "NOMBRE qr"}, headers=h).status_code == 409
    assert setup.query(Visita).count() == 2


@pytest.mark.parametrize("tenant,payload_changes,user,role,status", [
    ("a", {}, "resident", "RESIDENTE", 403),
    ("b", {"condominio_id": "b"}, "guard", "GUARDIA", 403),
    ("a", {"condominio_id": "b"}, "guard", "GUARDIA", 400),
    ("a", {"destino_id": "foreign"}, "guard", "GUARDIA", 400),
    ("a", {"nombre_visitante": "   "}, "guard", "GUARDIA", 422),
])
def test_scope_destination_and_input_denials(client, setup, tenant, payload_changes, user, role, status):
    payload = {**draft(), **payload_changes}
    result = client.post(f"/visitas/pendiente/{tenant}", json=payload, headers=headers(user, role))
    assert result.status_code == status, result.text
    assert setup.query(Visita).count() == 0


def test_revocation_rechecked_before_retry(client, setup):
    from backend.db.core import UserTenantScope
    payload = draft()
    h = headers("guard", "GUARDIA")
    assert client.post("/visitas/pendiente/a", json=payload, headers=h).status_code == 200
    setup.delete(setup.query(UserTenantScope).filter_by(usuario_id="guard", tenant_id="a").one())
    setup.commit()
    assert client.post("/visitas/pendiente/a", json=payload, headers=h).status_code == 403
    assert setup.query(Visita).count() == 1


def test_homonyms_for_other_houses_do_not_block_this_destination(client, setup):
    h = headers("guard", "GUARDIA")
    first = client.post("/visitas/pendiente/a", json=draft(), headers=h)
    assert first.status_code == 200, first.text
    second = client.post("/visitas/pendiente/a", json=draft(destino_id="other"), headers=h)
    assert second.status_code == 200, second.text
    assert first.json()["visita_id"] != second.json()["visita_id"]
    assert client.post("/visitas/pendiente/a", json=draft(destino_id="other"), headers=h).status_code == 409
    assert setup.query(Visita).count() == 2
