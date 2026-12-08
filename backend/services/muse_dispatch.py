"""Claim and publish one queued notice; ambiguous writes are never retried."""
from datetime import datetime, timedelta

from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import MuseNotice
from backend.services.muse_event_source import prepare_notice
from backend.services.muse_github_publisher import PublishConflict, PublishNotAttempted, PublishSuppressed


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
    ).update({MuseNotice.status: "uncertain", MuseNotice.error_code: "worker_interrupted"},
             synchronize_session=False)
    db.commit()
    return changed
