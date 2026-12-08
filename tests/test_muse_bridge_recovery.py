"""Restart and failure checks for AXS -> GitHub; never send to real Muse.

These checks use a disposable file database and a fake GitHub server. A new
SQLAlchemy engine represents a restarted AXS worker. They do not prove Muse
deduplication, its cursor persistence, or WhatsApp receipt.
"""
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.core import Base_CORE, MuseNotice
from backend.services.muse_dispatch import mark_abandoned_uncertain, publish_one, reconcile_one
from backend.services.muse_event_source import collect
from backend.services.muse_github_publisher import GithubPublisher
from tests.test_muse_event_source import bind, enter
from tests.test_reglas_acceso import setup  # noqa: F401 - shared route fixture


@pytest.fixture
def db_engine(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "restart.db"),
                           connect_args={"check_same_thread": False})
    Base_CORE.metadata.create_all(engine)
    yield engine
    engine.dispose()


@contextmanager
def reopened(db_engine):
    engine = create_engine(db_engine.url)
    try:
        with sessionmaker(bind=engine)() as db:
            yield db
    finally:
        engine.dispose()


class FakeGithub:
    def __init__(self):
        self.sha = "a" * 40
        self.payloads = []
        self.methods = []
        self.read_fails = False
        self.lose_write_reply = False
        self.conflict_once = False
        self.history = {}

    def handle(self, request):
        self.methods.append(request.method)
        if request.method == "GET":
            if self.read_fails:
                return httpx.Response(503)
            if request.url.path.endswith("/commits"):
                return httpx.Response(200, json=[{"sha": sha, "commit": {"committer": {
                    "date": item["date"]}}} for sha, item in reversed(self.history.items())])
            ref = request.url.params.get("ref")
            value = self.history.get(ref, {}).get("payload", {"version": "axs-muse-live-v1"})
            return httpx.Response(200, json={"sha": self.sha, "content":
                base64.b64encode(json.dumps(value).encode()).decode()})
        body = json.loads(request.content)
        assert body["sha"] == self.sha
        if self.conflict_once:
            self.conflict_once = False
            return httpx.Response(409)
        self.payloads.append(json.loads(base64.b64decode(body["content"])))
        self.sha = f"{len(self.payloads):040x}"
        self.history[self.sha] = {"payload": self.payloads[-1],
            "date": datetime.now(timezone.utc).isoformat()}
        if self.lose_write_reply:
            raise httpx.ReadTimeout("Simulated response loss after commit", request=request)
        return httpx.Response(200, json={"commit": {"sha": self.sha}})

    def publisher(self):
        return GithubPublisher("test/private", "test/bridge", "TEST_ONLY",
            client=httpx.Client(transport=httpx.MockTransport(self.handle)))


def test_queued_notice_survives_reopen_and_success_is_not_republished(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    assert collect(setup, "a") == 1
    server = FakeGithub()
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert collect(db, "a") == 0
        assert publish_one(db, "a", "binding-a", publisher) == "published"
    with reopened(db_engine) as db:
        assert collect(db, "a") == 0
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert db.query(MuseNotice).count() == 1
        assert db.query(MuseNotice).one().attempts == 1
    assert len(server.payloads) == 1


def test_events_accumulated_while_worker_is_down_are_captured_after_reopen(client, setup, db_engine):
    bind(setup)
    for _ in range(3):
        enter(client, "home")
    assert setup.query(MuseNotice).count() == 0
    server = FakeGithub()
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert collect(db, "a") == 3
        assert [publish_one(db, "a", "binding-a", publisher) for _ in range(4)] == [
            "published", "published", "published", "idle"]
    with reopened(db_engine) as db:
        assert collect(db, "a") == 0
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
    assert len(server.payloads) == len({p["event_id"] for p in server.payloads}) == 3


def test_rejected_conflict_is_retried_after_reopen_without_duplicate_commit(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.conflict_once = True
    publisher = server.publisher()
    now = datetime.utcnow()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher, now=now) == "queued"
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher, now=now+timedelta(seconds=31)) == "published"
        assert db.query(MuseNotice).one().attempts == 2
    assert len(server.payloads) == 1


def test_transient_github_read_failure_recovers_after_reopen(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.read_fails = True
    publisher = server.publisher()
    now = datetime.utcnow()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher, now=now) == "queued"
        due = db.query(MuseNotice).one().next_attempt_at
        assert due >= now + timedelta(seconds=30)
    server.read_fails = False
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert publish_one(db, "a", "binding-a", publisher, now=due) == "published"
        assert db.query(MuseNotice).one().attempts == 2
    assert server.methods == ["GET", "GET", "PUT"] and len(server.payloads) == 1


def test_read_retry_limit_stops_without_a_write(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.read_fails = True
    publisher = server.publisher()
    now = datetime.utcnow()
    for attempt in range(8):
        with reopened(db_engine) as db:
            status = publish_one(db, "a", "binding-a", publisher, now=now)
            row = db.query(MuseNotice).one()
            assert row.attempts == attempt + 1
            now = row.next_attempt_at
            assert status == ("blocked" if attempt == 7 else "queued")
    assert row.error_code == "read_retry_exhausted" and server.payloads == []


def test_committed_but_unacknowledged_write_is_not_repeated_after_reopen(client, setup, db_engine):
    """A missing PUT reply is reconciled with history without another PUT."""
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.lose_write_reply = True
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "uncertain"
        due = db.query(MuseNotice).one().next_attempt_at
    server.lose_write_reply = False
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert db.query(MuseNotice).one().status == "uncertain"
        assert reconcile_one(db, "b", "binding-a", publisher, now=due) == "idle"
        assert reconcile_one(db, "a", "another-binding", publisher, now=due) == "idle"
        assert reconcile_one(db, "a", "binding-a", publisher, now=due) == "published"
        row = db.query(MuseNotice).one()
        assert row.published_commit == server.sha
        assert row.error_code == "reconciled_from_history"
        assert row.attempts == 1
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert reconcile_one(db, "a", "binding-a", publisher) == "idle"
    assert len(server.payloads) == 1


def test_interrupted_claim_requires_reconciliation_after_reopen(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    row = setup.query(MuseNotice).one()
    row.status = "publishing"
    row.attempted_at = datetime.utcnow() - timedelta(minutes=3)
    setup.commit()
    server = FakeGithub()
    with reopened(db_engine) as db:
        assert mark_abandoned_uncertain(db, "a") == 1
        assert publish_one(db, "a", "binding-a", server.publisher()) == "idle"
        assert db.query(MuseNotice).one().error_code == "worker_interrupted"
    assert server.methods == []


def test_missing_history_match_stays_uncertain_without_replay(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    row = setup.query(MuseNotice).one()
    row.status, row.attempted_at = "uncertain", datetime.utcnow()
    setup.commit()
    server = FakeGithub()
    publisher = server.publisher()
    now = datetime.utcnow()
    with reopened(db_engine) as db:
        assert reconcile_one(db, "a", "binding-a", publisher, now=now) == "uncertain"
    with reopened(db_engine) as db:
        assert reconcile_one(db, "a", "binding-a", publisher, now=now+timedelta(seconds=15)) == "idle"
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert db.query(MuseNotice).one().status == "uncertain"
    assert server.methods == ["GET"] and server.payloads == []


def test_retry_is_suppressed_after_binding_revocation(client, setup, db_engine):
    binding = bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.read_fails = True
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "queued"
        due = db.query(MuseNotice).one().next_attempt_at
    binding.revoked_at = datetime.utcnow()
    setup.commit()
    server.read_fails = False
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher, now=due) == "suppressed"
    assert server.methods == ["GET"]


def test_retry_at_expiry_does_not_publish(client, setup, db_engine):
    binding = bind(setup)
    binding.expires_at = datetime.utcnow() + timedelta(seconds=10)
    setup.commit()
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.read_fails = True
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "queued"
        row = db.query(MuseNotice).one()
        assert row.next_attempt_at == row.expires_at
        due = row.next_attempt_at
    server.read_fails = False
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher, now=due) == "expired"
    assert server.methods == ["GET"]


def test_worker_cycle_reconciles_positive_history_without_put(client, setup, db_engine):
    from backend.services.muse_event_source import dispatch_cycle
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.lose_write_reply = True
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "uncertain"
        db.query(MuseNotice).one().next_attempt_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    server.lose_write_reply = False
    dispatch_cycle(sessionmaker(bind=db_engine), ("a", "binding-a", publisher))
    with reopened(db_engine) as db:
        assert db.query(MuseNotice).one().status == "published"
    assert len(server.payloads) == 1


def test_reconciliation_rate_limit_is_persisted_across_reopen(client, setup, db_engine):
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    row = setup.query(MuseNotice).one()
    row.status, row.attempted_at = "uncertain", datetime.utcnow()
    setup.commit()
    calls = []
    def handler(request):
        calls.append(request.method)
        return httpx.Response(429, headers={"Retry-After": "3600"})
    publisher = GithubPublisher("test/private", "test/live", "TEST_ONLY",
        client=httpx.Client(transport=httpx.MockTransport(handler)))
    now = datetime.utcnow()
    with reopened(db_engine) as db:
        assert reconcile_one(db, "a", "binding-a", publisher, now=now) == "uncertain"
        assert db.query(MuseNotice).one().next_attempt_at >= now + timedelta(hours=1)
    with reopened(db_engine) as db:
        assert reconcile_one(db, "a", "binding-a", publisher, now=now+timedelta(minutes=11)) == "idle"
    assert calls == ["GET"]


def test_worker_honors_rate_limit_across_notices_and_restarts(client, setup, db_engine):
    from backend.services.muse_event_source import dispatch_cycle
    bind(setup)
    enter(client, "home")
    enter(client, "home")
    collect(setup, "a")
    calls = []
    def handler(request):
        calls.append(request.method)
        return httpx.Response(429, headers={"Retry-After": "3600"})
    def fresh_publisher():
        return GithubPublisher("test/private", "test/live", "TEST_ONLY",
            client=httpx.Client(transport=httpx.MockTransport(handler)))
    dispatch_cycle(sessionmaker(bind=db_engine), ("a", "binding-a", fresh_publisher()))
    dispatch_cycle(sessionmaker(bind=db_engine), ("a", "binding-a", fresh_publisher()))
    assert calls == ["GET"]
    with reopened(db_engine) as db:
        rows = db.query(MuseNotice).all()
        assert sum(row.attempts for row in rows) == 1
        assert all(row.status == "queued" for row in rows)
