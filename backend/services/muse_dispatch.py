"""Claim and publish one queued notice; ambiguous writes are never retried."""
from datetime import datetime, timedelta

from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import MuseNotice
from backend.services.muse_event_source import prepare_notice
from backend.services.muse_github_publisher import (
    PublicationMatch, PublishConflict, PublishNotAttempted, PublishRetryable, PublishSuppressed,
)

MAX_READ_ATTEMPTS = 8
RECONCILE_DELAY = timedelta(minutes=10)


def _retry_read(notice, now, retry_after, *, rate_limited=False):
    delay = max(min(30 * 2 ** max(min(notice.attempts, MAX_READ_ATTEMPTS) - 1, 0), 300), retry_after)
    notice.next_attempt_at = min(now + timedelta(seconds=min(delay, 172800)), notice.expires_at)
    if notice.attempts >= MAX_READ_ATTEMPTS:
        notice.status = "blocked"
        notice.error_code = "rate_limit_retry_exhausted" if rate_limited else "read_retry_exhausted"
        return
    notice.status = "queued"
    # A due expired row is marked expired by prepare_notice, without a PUT.
    notice.error_code = "github_rate_limited" if rate_limited else "temporary_read_failure"


def publisher_deferred(db, tenant_id, binding_id, *, now=None):
    """Share a durable rate-limit pause across notices and worker restarts."""
    now = now or datetime.utcnow()
    _set_postgres_tenant(db, tenant_id)
    return db.query(MuseNotice.notice_id).filter(
        MuseNotice.condominio_id == tenant_id, MuseNotice.binding_id == binding_id,
        MuseNotice.status.in_(["queued", "uncertain", "blocked"]),
        MuseNotice.error_code.in_(["github_rate_limited", "rate_limit_retry_exhausted"]),
        MuseNotice.next_attempt_at > now, MuseNotice.expires_at > now,
    ).first() is not None


def publish_one(db, tenant_id, binding_id, publisher, *, now=None):
    now = now or datetime.utcnow()
    _set_postgres_tenant(db, tenant_id)
    notice = db.query(MuseNotice).filter(
        MuseNotice.condominio_id == tenant_id, MuseNotice.binding_id == binding_id,
        MuseNotice.status == "queued",
        MuseNotice.next_attempt_at <= now,
    ).order_by(MuseNotice.created_at, MuseNotice.notice_id).with_for_update(skip_locked=True).first()
    if not notice:
        return "idle"
    envelope = prepare_notice(db, tenant_id, notice.notice_id, now=now)
    if not envelope:
        notice.status = "expired" if notice.expires_at <= now else "suppressed"
        db.commit()
        return notice.status
    notice.status = "publishing"
    notice.attempted_at = now
    notice.attempts += 1
    notice.error_code = None
    notice_id = notice.notice_id
    db.commit()  # A crash from here must never cause an automatic repeat.

    db.expire_all()
    envelope = prepare_notice(db, tenant_id, notice_id, now=now)
    notice = db.query(MuseNotice).filter_by(condominio_id=tenant_id, notice_id=notice_id).one()
    if not envelope or notice.status != "publishing":
        if notice.status == "publishing":
            notice.status = "suppressed"
            db.commit()
        return "suppressed"
    def still_eligible():
        db.expire_all()
        # If the visitor name or event details changed after preparation, do not
        # publish a stale message to an external channel.
        return prepare_notice(db, tenant_id, notice_id, now=datetime.utcnow()) == envelope
    try:
        commit_sha = publisher.publish(envelope, now=now, before_write=still_eligible)
    except PublishConflict:
        notice.status = "queued"
        notice.next_attempt_at = now + timedelta(seconds=30)
        notice.error_code = "concurrent_update"
    except PublishRetryable as exc:
        _retry_read(notice, max(now, datetime.utcnow()), exc.retry_after,
                    rate_limited=exc.rate_limited)
    except PublishNotAttempted:
        notice.status = "blocked"
        notice.error_code = "publisher_unavailable"
    except PublishSuppressed:
        # No PUT was made. If only the underlying details changed, retry the
        # refreshed event; if the binding became ineligible, suppress it.
        db.expire_all()
        fresh = prepare_notice(db, tenant_id, notice_id, now=datetime.utcnow())
        if fresh and fresh != envelope:
            notice.status = "queued"
            notice.next_attempt_at = datetime.utcnow() + timedelta(seconds=30)
            notice.error_code = "details_changed_before_publication"
        else:
            notice.status = "suppressed"
            notice.error_code = None
    except Exception:
        # Includes a lost PUT response: the commit may already exist.
        notice.status = "uncertain"
        notice.error_code = "publication_unknown"
        notice.next_attempt_at = now + timedelta(seconds=30)
    else:
        notice.status = "published"
        notice.published_at = datetime.utcnow()
        notice.published_commit = commit_sha
        notice.error_code = None
    db.commit()
    return notice.status


def mark_abandoned_uncertain(db, tenant_id, *, now=None):
    """A stopped worker may have committed to GitHub before losing its reply."""
    now = now or datetime.utcnow()
    _set_postgres_tenant(db, tenant_id)
    changed = db.query(MuseNotice).filter(
        MuseNotice.condominio_id == tenant_id, MuseNotice.status == "publishing",
        MuseNotice.attempted_at < now - timedelta(minutes=2),
    ).update({MuseNotice.status: "uncertain", MuseNotice.error_code: "worker_interrupted",
              MuseNotice.next_attempt_at: now},
             synchronize_session=False)
    db.commit()
    return changed


def reconcile_one(db, tenant_id, binding_id, publisher, *, now=None):
    """Resolve only a positively matched commit, without ever publishing again."""
    now = now or datetime.utcnow()
    _set_postgres_tenant(db, tenant_id)
    row = db.query(MuseNotice).filter(
        MuseNotice.condominio_id == tenant_id, MuseNotice.binding_id == binding_id,
        MuseNotice.status == "uncertain", MuseNotice.next_attempt_at <= now,
        MuseNotice.expires_at > now,
    ).order_by(MuseNotice.created_at, MuseNotice.notice_id).with_for_update(skip_locked=True).first()
    if not row:
        return "idle"
    notice_id, attempted = row.notice_id, row.attempted_at or row.created_at
    # A durable lease bounds read traffic across restarts/concurrent workers.
    lease = row.next_attempt_at = now + RECONCILE_DELAY
    db.commit()
    retry_after, rate_limited = 0, False
    try:
        match = publisher.find_publication(notice_id, since=attempted)
    except PublishRetryable as exc:
        match, retry_after, rate_limited = None, exc.retry_after, exc.rate_limited
    except Exception:
        # An unreadable or incomplete history cannot prove that no PUT occurred.
        return "uncertain"
    _set_postgres_tenant(db, tenant_id)
    row = db.query(MuseNotice).filter(
        MuseNotice.condominio_id == tenant_id, MuseNotice.binding_id == binding_id,
        MuseNotice.notice_id == notice_id, MuseNotice.status == "uncertain",
        MuseNotice.next_attempt_at == lease,
    ).with_for_update().first()
    if not row:
        return "uncertain"
    if not isinstance(match, PublicationMatch):
        if rate_limited:
            row.error_code = "github_rate_limited"
        if retry_after > RECONCILE_DELAY.total_seconds():
            row.next_attempt_at = max(now, datetime.utcnow()) + timedelta(seconds=min(retry_after, 172800))
        if rate_limited or retry_after > RECONCILE_DELAY.total_seconds():
            db.commit()
        return "uncertain"
    row.status = "published"
    row.published_commit = match.commit_sha
    row.published_at = match.committed_at
    row.error_code = "reconciled_from_history"
    db.commit()
    return "published"
