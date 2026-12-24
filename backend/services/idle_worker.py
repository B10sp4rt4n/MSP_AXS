"""Wake-on-commit scheduling for isolated AXS environments.

The durable outboxes remain the source of truth. A local wakeup is only a
hint; after a crash or external insert the bounded watchdog reconciles again.
No DB listener or persistent polling connection is created by this module.
"""
import asyncio
import logging
import os
import threading
import time

logger = logging.getLogger("axs.finops")
_signals = {}
_lock = threading.Lock()
_installed = False
_KEY = "_axs_finops_outbox_wake"


def enabled():
    return os.getenv("AXS_FINOPS_ADAPTIVE_WORKERS", "").lower() in ("1", "true")


def mark_after_commit(session, channel):
    if enabled():
        session.info.setdefault(_KEY, set()).add(channel)


def _after_commit(session):
    # A savepoint is not the durable transaction. Wait for the outer commit.
    if session.in_nested_transaction():
        return
    channels = session.info.pop(_KEY, set())
    with _lock:
        targets = [_signals.get(channel) for channel in channels]
    for signal in targets:
        if signal is None:
            continue
        loop, wake = signal
        try:
            loop.call_soon_threadsafe(wake.set)
        except RuntimeError:
            # A stopped process must never make a committed transaction fail.
            pass


def _after_rollback(session):
    if not session.in_nested_transaction():
        session.info.pop(_KEY, None)


def install_session_hooks():
    global _installed
    with _lock:
        if _installed:
            return
        from sqlalchemy import event
        from sqlalchemy.orm import Session
        event.listen(Session, "after_commit", _after_commit)
        event.listen(Session, "after_rollback", _after_rollback)
        _installed = True


async def run_adaptive(channel, cycle, *, hot_seconds, idle_seconds=900,
                       retry_window_seconds=330, clock=time.monotonic):
    """cycle() returns True when work was attempted or a retry is needed.

    Startup and active/retry periods retain the original polling interval.
    When idle, wait for a committed local enqueue or a bounded watchdog.
    An enqueue during a scan cannot be missed (clear before scanning).
    """
    install_session_hooks()
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()
    with _lock:
        if channel in _signals:
            raise RuntimeError("Duplicate adaptive worker channel")
        _signals[channel] = (loop, wake)
    warm_until = clock() + retry_window_seconds
    was_cold = False
    try:
        logger.info("FinOps adaptive worker started: %s", channel)
        while True:
            wake.clear()
            try:
                busy = await asyncio.to_thread(cycle)
            except Exception as exc:
                busy = True
                logger.warning("FinOps worker retry: %s (%s)", channel, type(exc).__name__)
            now = clock()
            if busy:
                warm_until = now + retry_window_seconds
            cold = now >= warm_until
            if cold != was_cold:
                logger.info("FinOps worker %s: %s", channel, "idle" if cold else "active")
                was_cold = cold
            if not cold:
                # Same hot cadence as before; coalesce repeated wake hints.
                await asyncio.sleep(hot_seconds)
                continue
            try:
                await asyncio.wait_for(wake.wait(), timeout=idle_seconds)
                # Preserve hot cadence for work arriving during a cold period.
                warm_until = clock() + retry_window_seconds
            except asyncio.TimeoutError:
                # Watchdog: discover durable work not signaled by this process.
                pass
    finally:
        with _lock:
            if _signals.get(channel) == (loop, wake):
                _signals.pop(channel, None)
