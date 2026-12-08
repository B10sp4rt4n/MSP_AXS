"""Authenticated AXS pairing using a fake Muse transport and synthetic homes."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.db.core import MuseBinding, MusePairing
from backend.services import muse_pairing
from backend.services.muse_github_publisher import PublishNotAttempted
from backend.services.muse_event_source import collect, prepare_notice
from tests.test_reglas_acceso import db_engine, setup, headers
from tests.test_muse_event_source import enter

BASE = "/muse/piloto/a/vinculacion"


class FakePublisher:
    def __init__(self, fail=False):
        self.code = None
        self.fail = fail

    def publish_pairing(self, event_id, code, expires, *, now, before_write):
        assert before_write()
        self.code = code
        if self.fail:
            raise TimeoutError("lost acknowledgement")
        return "b" * 40


@pytest.fixture
def pilot(monkeypatch):
    for key, value in {
        "AXS_MUSE_PAIRING_ENABLED": "true", "AXS_MUSE_PUBLISH_TENANT": "a",
        "AXS_MUSE_PAIRING_USER": "resident", "AXS_MUSE_PAIRING_HOME": "home",
        "AXS_MUSE_PUBLISH_BINDING": "binding-a",
        "AXS_MUSE_WATCHER_UNTIL": (datetime.now(timezone.utc)+timedelta(hours=48)).isoformat(),
    }.items():
        monkeypatch.setenv(key, value)
    publisher = FakePublisher()
    monkeypatch.setattr(muse_pairing, "make_publisher", lambda: publisher)
    return publisher


def start(client):
    return client.post(BASE+"/iniciar", json={"consentimiento": True},
                       headers=headers("resident", "RESIDENTE"))


def confirm(client, code):
    return client.post(BASE+"/confirmar", json={"codigo": code},
                       headers=headers("resident", "RESIDENTE"))


def test_authenticated_code_links_only_resident_home_for_48_hours(client, setup, pilot):
    response = start(client)
    assert response.status_code == 200, response.text
    assert response.json()["estado"] == "esperando_codigo"
    assert pilot.code and pilot.code not in response.text
    pairing = setup.query(MusePairing).one()
    assert pilot.code not in pairing.code_hash and pairing.status == "awaiting"
    result = confirm(client, pilot.code)
    assert result.status_code == 200, result.text
    binding = setup.query(MuseBinding).one()
    assert (binding.usuario_id, binding.casa_id, binding.condominio_id) == ("resident", "home", "a")
    assert timedelta(hours=47) < binding.expires_at - binding.starts_at <= timedelta(hours=48)
    assert setup.query(MusePairing).one().status == "verified"
    assert confirm(client, pilot.code).status_code == 409


def test_code_needs_explicit_consent_and_the_allowed_resident(client, setup, pilot):
    h = headers("resident", "RESIDENTE")
    assert client.post(BASE+"/iniciar", json={"consentimiento": False}, headers=h).status_code == 422
    assert client.post(BASE+"/iniciar", json={"consentimiento": True, "casa_id": "other"}, headers=h).status_code == 422
    assert client.post(BASE+"/iniciar", json={"consentimiento": True},
        headers=headers("guard", "GUARDIA")).status_code == 403
    assert client.post(BASE+"/iniciar", json={"consentimiento": True}).status_code == 401
    assert setup.query(MuseBinding).count() == 0


def test_attempt_limit_and_expired_code_fail_closed(client, setup, pilot):
    assert start(client).status_code == 200
    wrong = "0"*10 if pilot.code != "0"*10 else "1"*10
    for _ in range(5):
        assert confirm(client, wrong).status_code == 403
    assert confirm(client, pilot.code).status_code == 409
    assert setup.query(MuseBinding).count() == 0
    pair = setup.query(MusePairing).one()
    pair.created_at = datetime.utcnow() - timedelta(seconds=31)
    pair.expires_at = pair.created_at + timedelta(minutes=10)
    setup.commit()
    assert start(client).status_code == 200
    row = setup.query(MusePairing).one()
    row.expires_at = datetime.utcnow() - timedelta(seconds=1)
    setup.commit()
    assert confirm(client, pilot.code).status_code == 409


def test_unknown_publish_outcome_allows_received_code_but_never_claims_delivery(client, setup, monkeypatch):
    for key, value in {"AXS_MUSE_PAIRING_ENABLED": "true", "AXS_MUSE_PUBLISH_TENANT": "a",
        "AXS_MUSE_PAIRING_USER": "resident", "AXS_MUSE_PAIRING_HOME": "home",
        "AXS_MUSE_PUBLISH_BINDING": "binding-a",
        "AXS_MUSE_WATCHER_UNTIL": (datetime.now(timezone.utc)+timedelta(hours=48)).isoformat()}.items():
        monkeypatch.setenv(key, value)
    publisher = FakePublisher(fail=True)
    monkeypatch.setattr(muse_pairing, "make_publisher", lambda: publisher)
    response = start(client)
    assert response.json()["publicacion"] == "incierta"
    assert confirm(client, publisher.code).status_code == 200


def test_pairing_read_failure_logs_only_safe_category(client, setup, pilot, monkeypatch, caplog):
    class UnavailablePublisher:
        code = None

        def publish_pairing(self, event_id, code, expires, *, now, before_write):
            self.code = code
            request = httpx.Request("GET", "https://api.github.com/private", headers={"Authorization": "Bearer secret-test-token"})
            response = httpx.Response(404, request=request)
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise PublishNotAttempted("sensitive exception text") from exc

    publisher = UnavailablePublisher()
    monkeypatch.setattr(muse_pairing, "make_publisher", lambda: publisher)
    response = start(client)
    assert response.status_code == 503
    assert setup.query(MusePairing).one().status == "blocked"
    assert "github_read_http_404" in caplog.text
    assert all(value not in caplog.text for value in (publisher.code, "secret-test-token", "sensitive exception text"))


def test_revocation_blocks_queued_notice(client, setup, pilot):
    assert start(client).status_code == 200
    assert confirm(client, pilot.code).status_code == 200
    enter(client, "home")
    assert collect(setup, "a") == 1
    from backend.db.core import MuseNotice
    notice = setup.query(MuseNotice).one()
    response = client.post(BASE+"/revocar", headers=headers("resident", "RESIDENTE"))
    assert response.status_code == 200 and response.json()["estado"] == "no_vinculado"
    assert prepare_notice(setup, "a", notice.notice_id) is None


def test_cancel_before_confirmation_invalidates_pending_code(client, setup, pilot):
    assert start(client).status_code == 200
    assert client.post(BASE+"/revocar", headers=headers("resident", "RESIDENTE")).status_code == 200
    assert confirm(client, pilot.code).status_code == 409
    assert setup.query(MuseBinding).count() == 0


def test_binding_never_outlives_the_muse_watch(client, setup, pilot, monkeypatch):
    deadline = datetime.now(timezone.utc) + timedelta(hours=1)
    monkeypatch.setenv("AXS_MUSE_WATCHER_UNTIL", deadline.isoformat())
    assert start(client).status_code == 200
    assert confirm(client, pilot.code).status_code == 200
    assert setup.query(MuseBinding).one().expires_at == deadline.replace(tzinfo=None)


def test_binding_status_discloses_when_names_are_included(client, setup, pilot, monkeypatch):
    monkeypatch.delenv("AXS_MUSE_INCLUDE_VISITOR_NAME", raising=False)
    response = client.get(BASE, headers=headers("resident", "RESIDENTE"))
    assert response.json()["nombre_visitante_incluido"] is False
    monkeypatch.setenv("AXS_MUSE_INCLUDE_VISITOR_NAME", "true")
    response = client.get(BASE, headers=headers("resident", "RESIDENTE"))
    assert response.json()["nombre_visitante_incluido"] is True
    monkeypatch.delenv("AXS_MUSE_INCLUDE_VISITOR_NAME", raising=False)
    assert start(client).status_code == 200
    assert confirm(client, pilot.code).status_code == 200
    response = client.get(BASE, headers=headers("resident", "RESIDENTE"))
    assert response.json()["nombre_visitante_incluido"] is False
    monkeypatch.setenv("AXS_MUSE_INCLUDE_VISITOR_NAME", "true")
    response = client.get(BASE, headers=headers("resident", "RESIDENTE"))
    assert response.json()["nombre_visitante_incluido"] is True
    monkeypatch.setenv("AXS_MUSE_PAIRING_HOME", "other")
    response = client.get(BASE, headers=headers("resident", "RESIDENTE"))
    assert response.json()["nombre_visitante_incluido"] is False
