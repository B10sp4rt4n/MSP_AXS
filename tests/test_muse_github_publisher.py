"""Fake GitHub only: exercise publication, privacy, and ambiguous outcomes."""
import base64
from datetime import datetime, timedelta, timezone
import json

import httpx

from backend.db.core import MuseNotice, Visita
from backend.services.muse_dispatch import mark_abandoned_uncertain, publish_one
from backend.services.muse_event_source import collect
from backend.services.muse_github_publisher import GithubPublisher, MESSAGE
from tests.test_reglas_acceso import db_engine, setup
from tests.test_muse_event_source import bind, enable_names, enter
from tests.test_reglas_acceso import headers


def github(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GithubPublisher("owner/private-repo", "codex/pilot", "TEST_TOKEN", client=client)


def control():
    return {"sha": "a" * 40, "content": base64.b64encode(
        b'{"version":"axs-muse-live-v1","active":false}').decode()}


def test_one_real_route_event_creates_one_generic_commit_but_not_a_receipt(client, setup):
    bind(setup)
    visit_id = enter(client, "home")
    assert collect(setup, "a") == 1
    writes = []
    def handler(request):
        assert request.headers["Authorization"] == "Bearer TEST_TOKEN"
        if request.method == "GET":
            return httpx.Response(200, json=control())
        body = json.loads(request.content)
        payload = json.loads(base64.b64decode(body["content"]))
        writes.append(payload)
        assert body["sha"] == "a" * 40 and body["branch"] == "codex/pilot"
        return httpx.Response(200, json={"commit": {"sha": "b" * 40}})
    publisher = github(handler)
    assert publish_one(setup, "a", "unrelated-binding", publisher) == "idle"
    assert publish_one(setup, "a", "binding-a", publisher) == "published"
    assert publish_one(setup, "a", "binding-a", publisher) == "idle"
    row = setup.query(MuseNotice).one()
    assert row.published_commit == "b" * 40 and row.status == "published"
    assert len(writes) == 1 and writes[0]["event_id"] == row.notice_id
    assert writes[0]["message"] == MESSAGE and writes[0]["business_actions_allowed"] is False
    serialized = json.dumps(writes)
    assert all(secret not in serialized for secret in ["Test", '"resident"', '"home"', visit_id, "TEST_TOKEN"])
    # GitHub's commit receipt is intentionally not treated as WhatsApp delivery.
    assert "delivered" not in writes[0]


def test_named_entry_is_published_only_when_explicitly_enabled(client, setup, monkeypatch):
    enable_names(monkeypatch)
    bind(setup)
    visit_id = enter(client, "home")
    assert collect(setup, "a") == 1
    writes = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=control())
        body = json.loads(request.content)
        writes.append(json.loads(base64.b64decode(body["content"])))
        return httpx.Response(200, json={"commit": {"sha": "b" * 40}})
    assert publish_one(setup, "a", "binding-a", github(handler)) == "published"
    assert writes[0]["message"].startswith("AXS: Entrada registrada.\nVisita: Test\nHora: ")
    assert all(secret not in json.dumps(writes) for secret in [visit_id, '"home"', "TEST_TOKEN"])


def test_publisher_keeps_generic_message_when_name_sharing_is_disabled(monkeypatch):
    monkeypatch.delenv("AXS_MUSE_INCLUDE_VISITOR_NAME", raising=False)
    writes = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=control())
        writes.append(json.loads(base64.b64decode(json.loads(request.content)["content"])))
        return httpx.Response(200, json={"commit": {"sha": "b" * 40}})
    now = datetime.now(timezone.utc)
    github(handler).publish({"event_id": "muse_" + "a" * 32,
        "expires_at": (now + timedelta(hours=1)).isoformat(), "message": "Nombre privado"}, now=now)
    assert writes[0]["message"] == MESSAGE
    assert "Nombre privado" not in json.dumps(writes)


def test_changed_name_during_github_read_retries_without_publishing_stale_notice(client, setup, monkeypatch):
    enable_names(monkeypatch)
    bind(setup)
    visit_id = enter(client, "home")
    assert collect(setup, "a") == 1
    methods, writes = [], []
    def handler(request):
        methods.append(request.method)
        if request.method == "GET":
            if len(methods) == 1:
                setup.query(Visita).filter_by(visita_id=visit_id).one().nombre_visitante = "Otro nombre"
                setup.commit()
            return httpx.Response(200, json=control())
        writes.append(json.loads(base64.b64decode(json.loads(request.content)["content"])))
        return httpx.Response(200, json={"commit": {"sha": "b" * 40}})
    publisher, now = github(handler), datetime.utcnow()
    assert publish_one(setup, "a", "binding-a", publisher, now=now) == "queued"
    assert methods == ["GET"]
    assert publish_one(setup, "a", "binding-a", publisher, now=now+timedelta(seconds=31)) == "published"
    assert methods == ["GET", "GET", "PUT"]
    assert len(writes) == 1 and "Visita: Otro nombre\n" in writes[0]["message"]


def test_lost_write_response_is_uncertain_and_is_not_retried(client, setup):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    puts = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=control())
        puts.append(1)
        raise httpx.ReadTimeout("simulated lost response", request=request)
    publisher = github(handler)
    assert publish_one(setup, "a", "binding-a", publisher) == "uncertain"
    assert publish_one(setup, "a", "binding-a", publisher) == "idle"
    assert len(puts) == 1 and setup.query(MuseNotice).one().error_code == "publication_unknown"


def test_conflict_can_retry_after_delay_because_github_rejected_write(client, setup):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    outcomes = [409, 200]
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=control())
        code = outcomes.pop(0)
        return httpx.Response(code, json={"commit": {"sha": "c" * 40}})
    publisher, now = github(handler), datetime.utcnow()
    assert publish_one(setup, "a", "binding-a", publisher, now=now) == "queued"
    assert publish_one(setup, "a", "binding-a", publisher, now=now+timedelta(seconds=5)) == "idle"
    assert publish_one(setup, "a", "binding-a", publisher, now=now+timedelta(seconds=31)) == "published"
    assert setup.query(MuseNotice).one().attempts == 2


def test_missing_control_blocks_without_making_a_write(client, setup):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    calls = []
    def handler(request):
        calls.append(request.method)
        return httpx.Response(404, json={"message": "not found"})
    assert publish_one(setup, "a", "binding-a", github(handler)) == "blocked"
    assert calls == ["GET"] and setup.query(MuseNotice).one().status == "blocked"


def test_revocation_during_read_stops_before_github_write(client, setup):
    binding = bind(setup)
    enter(client, "home")
    collect(setup, "a")
    methods = []
    def handler(request):
        methods.append(request.method)
        if request.method == "GET":
            binding.revoked_at = datetime.utcnow()
            setup.commit()
            return httpx.Response(200, json=control())
        raise AssertionError("A revoked binding must never publish")
    assert publish_one(setup, "a", "binding-a", github(handler)) == "suppressed"
    assert methods == ["GET"]


def test_interrupted_worker_is_marked_uncertain_instead_of_replaying(client, setup):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    notice = setup.query(MuseNotice).one()
    notice.status = "publishing"
    notice.attempted_at = datetime.utcnow()-timedelta(minutes=3)
    setup.commit()
    assert mark_abandoned_uncertain(setup, "a") == 1
    setup.refresh(notice)
    assert notice.status == "uncertain" and notice.error_code == "worker_interrupted"


def test_rapid_entry_and_exit_publish_distinct_commits_in_order(client, setup):
    bind(setup)
    visit_id = enter(client, "home")
    assert client.patch(f"/visitas/{visit_id}/salida", headers=headers("guard", "GUARDIA")).status_code == 200
    assert collect(setup, "a") == 2
    state = {"sha": "a" * 40, "versions": []}
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={**control(), "sha": state["sha"]})
        body = json.loads(request.content)
        assert body["sha"] == state["sha"]
        state["versions"].append(json.loads(base64.b64decode(body["content"])))
        state["sha"] = ("b" if len(state["versions"]) == 1 else "c") * 40
        return httpx.Response(200, json={"commit": {"sha": state["sha"]}})
    publisher = github(handler)
    assert publish_one(setup, "a", "binding-a", publisher) == "published"
    assert publish_one(setup, "a", "binding-a", publisher) == "published"
    ordered = setup.query(MuseNotice).order_by(MuseNotice.created_at, MuseNotice.notice_id).all()
    assert [item["event_id"] for item in state["versions"]] == [row.notice_id for row in ordered]
    assert len({x["event_id"] for x in state["versions"]}) == 2
    assert all(x["message"] == MESSAGE for x in state["versions"])


def test_pairing_challenge_is_time_limited_and_contains_no_visit_data():
    writes = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=control())
        body = json.loads(request.content)
        writes.append(json.loads(base64.b64decode(body["content"])))
        return httpx.Response(200, json={"commit": {"sha": "d"*40}})
    now = datetime.now(timezone.utc)
    github(handler).publish_pairing("muse_"+"a"*32, "ABCDEF1234",
        now+timedelta(minutes=9), now=now, before_write=lambda: True)
    assert len(writes) == 1 and "ABCDEF1234" in writes[0]["message"]
    assert writes[0]["business_actions_allowed"] is False
    assert not any(field in writes[0] for field in ("casa_id", "visita_id", "telefono"))
