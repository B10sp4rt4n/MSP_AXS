"""ECC-AXS-04: admission, signed control-plane wake, bounded drain and request hint.

No provider credentials, transactions or network calls in this module.
A wake is NOT a business event or proof of delivery. The existing outboxes
remain authoritative. All profile switches are opt-in and fail back to legacy.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Mapping
from urllib.parse import urlsplit

logger = logging.getLogger("axs.ecc_demand")
WAKE_PATH = "/internal/ecc-demand/reconcile"
SIGN_WINDOW = 60
MAX_NONCES = 2048


def _on(env, key):
    return env.get(key, "").lower() == "true"


@dataclass(frozen=True)
class Policy:
    requested: bool
    active: bool
    role: str
    reason: str
    secret: str = field(default="", repr=False)
    wake_url: str = ""


def policy(env: Mapping[str, str] | None = None) -> Policy:
    env = os.environ if env is None else env
    role = env.get("AXS_ECC_ROLE", "")
    if not _on(env, "AXS_ECC_DEMAND_ENABLED"):
        return Policy(False, False, role, "legacy_default")
    fail = lambda reason: Policy(True, False, role, reason)
    # Release gate for the internal watchdog and always-running web service.
    if not _on(env, "AXS_ECC_IDLE_WATCHDOG_VERIFIED"):
        return fail("watchdog_not_verified")
    if not _on(env, "AXS_ECC_WEB_ALWAYS_ON_VERIFIED"):
        return fail("web_availability_not_verified")
    if not _on(env, "AXS_ECC_IDLE_600_APPROVED"):
        return fail("idle_fallback_not_approved")
    if role not in ("web", "gateway"):
        return fail("unknown_role")
    secret = env.get("AXS_ECC_WAKE_SECRET", "")
    if len(secret.encode()) < 32:
        return fail("missing_control_secret")
    # Do NOT silently suspend an entitled proactive or retention function.
    if _on(env, "AXS_MUSE_SOURCE_ENABLED") or _on(env, "AXS_MUSE_PUBLISH_ENABLED"):
        return fail("muse_requires_separate_validation")
    if _on(env, "AXS_ID_RETENTION_SCHEMA_ENABLED") or _on(env, "AXS_ID_RETENTION_PILOT_ENABLED"):
        return fail("retention_requires_separate_sla")
    url = env.get("AXS_ECC_WAKE_URL", "")
    if role == "gateway":
        try:
            u = urlsplit(url)
            # Fixed deployer-supplied HTTPS destination, no user URL or redirect.
            valid = u.scheme == "https" and u.hostname and not u.username and not u.password and u.port in (None, 443) and u.path == WAKE_PATH and not u.query and not u.fragment
        except ValueError:
            valid = False
        if not valid:
            return fail("invalid_web_wake_url")
    return Policy(True, True, role, "watchdog_demand", secret, url)


def demand_connections() -> bool:
    return policy().active


@dataclass
class CycleReport:
    delivered: int = 0
    next_due: datetime | None = None
    degraded: bool = False
    cycles: int = 0

    def observe(self, due):
        if due is not None and (self.next_due is None or due < self.next_due):
            self.next_due = due

    def due_now(self, now):
        return self.next_due is not None and self.next_due <= now

    def as_dict(self):
        due = self.next_due
        if due is not None:
            due = due.replace(tzinfo=timezone.utc) if due.tzinfo is None else due.astimezone(timezone.utc)
        return {"delivered": self.delivered, "cycles": self.cycles,
                "degraded": self.degraded, "pending": None if self.degraded else due is not None,
                "next_due_utc": due.isoformat() if due else None}


def bounded_drain(cycle, *, limit=5, clock=datetime.utcnow):
    """Stop on no currently due work or uncertainty. Never mark a degraded scan empty."""
    if not 1 <= limit <= 20:
        raise ValueError("invalid cycle limit")
    total = CycleReport()
    for _ in range(limit):
        obs = CycleReport(cycles=1)
        try:
            cycle(obs)
        except Exception as exc:
            logger.warning("ECC scan incomplete (%s)", type(exc).__name__)
            obs.degraded = True
        total.delivered += obs.delivered
        total.cycles += 1
        total.next_due = obs.next_due
        total.degraded = obs.degraded
        if obs.degraded or not obs.due_now(clock()):
            break
        # A locked/failed item does not justify a tight loop.
        if not obs.delivered:
            break
    return total


class DemandRunner:
    """One in-flight drain per process, coalesce overlapping signals without losing new ones."""
    def __init__(self, cycle, *, limit=5):
        self.cycle = cycle
        self.limit = limit
        self.lock = asyncio.Lock()
        self.generation = 0
        self.completed = 0
        self.last = None

    async def wake(self):
        self.generation += 1
        ticket = self.generation
        async with self.lock:
            if ticket <= self.completed:
                return self.last
            snapshot = self.generation
            task = asyncio.create_task(asyncio.to_thread(bounded_drain, self.cycle, limit=self.limit))
            try:
                result = await asyncio.shield(task)
            except asyncio.CancelledError:
                # A SQL call in the thread cannot be cancelled safely. Keep lock
                # until it returns so a second drain cannot race in this process.
                await task
                raise
            self.last = result
            self.completed = snapshot
            return result


_HINT = contextvars.ContextVar("axs_ecc_request_hint", default=None)


def note_outbox_attempt():
    """A mutable request-local hint survives Starlette threadpool context copies.
    A rolled back transaction may trigger a harmless scan. It cannot publish an
    uncommitted row or claim business success. Marking outside requests is a no-op.
    """
    hint = _HINT.get()
    if hint is not None:
        hint["dirty"] = True


class DemandHintMiddleware:
    """Emit after the full ASGI call (including transaction/dependency teardown).
    No signal from health/read paths unless a real durable security attempt occurred.
    """
    def __init__(self, app, notify):
        self.app = app
        self.notify = notify

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        hint = {"dirty": False}
        token = _HINT.set(hint)
        try:
            await self.app(scope, receive, send)
        finally:
            _HINT.reset(token)
            if hint["dirty"]:
                try:
                    await self.notify()
                except Exception as exc:
                    # CORE is already authoritative; no retry loop or user response rewrite.
                    logger.warning("ECC wake hint pending (%s)", type(exc).__name__)


def _message(ts, nonce):
    return f"v1\nPOST\n{WAKE_PATH}\n{ts}\n{nonce}".encode()


def signed_headers(secret, *, now=None, nonce=None):
    ts = str(int(time.time() if now is None else now))
    nonce = nonce or secrets.token_hex(16)
    sig = hmac.new(secret.encode(), _message(ts, nonce), hashlib.sha256).hexdigest()
    return {"X-AXS-ECC-Timestamp": ts, "X-AXS-ECC-Nonce": nonce, "X-AXS-ECC-Signature": sig}


class WakeVerifier:
    """Short-lived HMAC capability. Replay cache is bounded and process-local.
    Restart/multiple replicas may replay an in-window wake; drain is idempotent.
    """
    def __init__(self, secret):
        if len(secret.encode()) < 32:
            raise ValueError("control secret too short")
        self.secret = secret
        self.seen = {}

    def verify(self, headers, *, now=None):
        now = time.time() if now is None else now
        ts = headers.get("x-axs-ecc-timestamp", "")
        nonce = headers.get("x-axs-ecc-nonce", "")
        sig = headers.get("x-axs-ecc-signature", "")
        if not re.fullmatch(r"[0-9]{1,12}", ts) or not re.fullmatch(r"[0-9a-f]{32}", nonce) or not re.fullmatch(r"[0-9a-f]{64}", sig):
            return False
        stamp = int(ts)
        if abs(now-stamp) > SIGN_WINDOW:
            return False
        expected = hmac.new(self.secret.encode(), _message(ts, nonce), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return False
        self.seen = {n: expiry for n, expiry in self.seen.items() if expiry >= now}
        if nonce in self.seen or len(self.seen) >= MAX_NONCES:
            return False
        self.seen[nonce] = stamp + SIGN_WINDOW
        return True


class IdleWatchdog:
    """Keep HTTP awake and close DB connections between work.
    Reconcile on start, at next known due time, or bounded idle timeout;
    hints coalesce through DemandRunner. An uncertain scan uses legacy 15s retry.
    """
    def __init__(self, runner, *, idle_seconds=570, retry_seconds=15, clock=datetime.utcnow):
        if not 0 < idle_seconds <= 600 or not 0 < retry_seconds <= 15:
            raise ValueError("unsafe watchdog interval")
        self.runner=runner
        self.idle_seconds=idle_seconds
        self.retry_seconds=retry_seconds
        self.clock=clock
        self.changed=asyncio.Event()
        self.last_started=None

    def next_delay(self, report):
        if report is None or report.degraded:
            return self.retry_seconds
        if report.next_due is None:
            return self.idle_seconds
        delta=(report.next_due-self.clock()).total_seconds()
        return min(self.idle_seconds, max(1,delta)) if delta>0 else self.retry_seconds

    async def notify(self):
        self.last_started=time.monotonic()
        try:
            result=await self.runner.wake()
            logger.info("ECC audit: delivered=%d cycles=%d degraded=%s pending=%s",
                        result.delivered, result.cycles, result.degraded,
                        result.next_due is not None)
            return result
        except Exception:
            self.runner.last=CycleReport(degraded=True)
            raise
        finally:
            self.changed.set()

    async def run(self):
        # This watchdog is intentionally in the always-available web service.
        # Production serverless sleep may not be enabled with this policy.
        try:
            await self.notify()
        except Exception as exc:
            logger.warning("ECC startup scan pending (%s)", type(exc).__name__)
        while True:
            # Clear before reading last result so concurrent completion cannot
            # discard a signal while using an outdated next due time.
            self.changed.clear()
            delay=self.next_delay(self.runner.last)
            if self.last_started is not None:
                delay=min(delay,max(0.01,self.idle_seconds-(time.monotonic()-self.last_started)))
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=delay)
            except asyncio.TimeoutError:
                try:
                    await self.notify()
                except Exception as exc:
                    logger.warning("ECC watchdog pending (%s)", type(exc).__name__)
                    await asyncio.sleep(self.retry_seconds)
