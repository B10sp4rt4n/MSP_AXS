"""Restart and failure checks for AXS -> GitHub; never send to real Muse.

These checks use a disposable file database and a fake GitHub server. A new
SQLAlchemy engine represents a restarted AXS worker. They do not prove Muse
deduplication, its cursor persistence, or WhatsApp receipt.
"""
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta
import json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.core import Base_CORE, MuseNotice
from backend.services.muse_dispatch import mark_abandoned_uncertain, publish_one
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

    def handle(self, request):
        self.methods.append(request.method)
        if request.method == "GET":
            if self.read_fails:
                return httpx.Response(503)
            return httpx.Response(200, json={"sha": self.sha, "content":
                base64.b64encode(b'{"version":"axs-muse-live-v1"}').decode()})
        body = json.loads(request.content)
        assert body["sha"] == self.sha
        if self.conflict_once:
            self.conflict_once = False
            return httpx.Response(409)
        self.payloads.append(json.loads(base64.b64decode(body["content"])))
        self.sha = f"{len(self.payloads):040x}"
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


def test_transient_github_read_failure_does_not_recover_automatically(client, setup, db_engine):
    """Known gap: a safe pre-write 503 leaves a blocked row for intervention."""
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.read_fails = True
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "blocked"
    server.read_fails = False
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert db.query(MuseNotice).one().status == "blocked"
    assert server.methods == ["GET"] and server.payloads == []


def test_committed_but_unacknowledged_write_is_not_repeated_after_reopen(client, setup, db_engine):
    """An uncertain row needs reconciliation; suppressing repeats is not recovery."""
    bind(setup)
    enter(client, "home")
    collect(setup, "a")
    server = FakeGithub()
    server.lose_write_reply = True
    publisher = server.publisher()
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "uncertain"
    server.lose_write_reply = False
    with reopened(db_engine) as db:
        assert publish_one(db, "a", "binding-a", publisher) == "idle"
        assert db.query(MuseNotice).one().status == "uncertain"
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
