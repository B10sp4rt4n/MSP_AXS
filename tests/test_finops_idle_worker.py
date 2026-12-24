"""Run with python -m unittest discover; uses real SQLAlchemy transactions."""
import asyncio
import os
import threading
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
try:
    from backend.services import idle_worker as idle
except ModuleNotFoundError:
    import idle_worker as idle


class FinOpsIdleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env=patch.dict(os.environ, {"AXS_FINOPS_ADAPTIVE_WORKERS":"1"})
        self.env.start()
        self.engine=create_engine("sqlite://", poolclass=NullPool)
        self.task=None
        self.calls=[]

    async def asyncTearDown(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.engine.dispose()
        self.env.stop()

    async def until(self, pred, timeout=1):
        loop=asyncio.get_running_loop()
        end=loop.time()+timeout
        while not pred():
            if loop.time() >= end:
                self.fail("condition timed out")
            await asyncio.sleep(.001)

    async def start(self, cycle=None, *, hot=.01, cold=.25, warm=0):
        def default():
            self.calls.append("scan")
            return False
        self.task=asyncio.create_task(idle.run_adaptive(
            "audit",cycle or default,hot_seconds=hot,idle_seconds=cold,
            retry_window_seconds=warm))
        await self.until(lambda: len(self.calls)>0)
        await asyncio.sleep(.008)

    def commit(self, *, nested=False, rollback=False):
        with Session(self.engine) as db:
            db.execute(text("select 1"))
            if nested:
                with db.begin_nested():
                    idle.mark_after_commit(db,"audit")
            else:
                idle.mark_after_commit(db,"audit")
            if rollback:
                db.rollback()
            else:
                db.commit()

    async def test_cold_quiet_and_watchdog(self):
        await self.start(cold=.10)
        await asyncio.sleep(.035)
        self.assertEqual(len(self.calls),1)
        await self.until(lambda:len(self.calls)>=2)

    async def test_wake_on_outer_commit(self):
        await self.start()
        await asyncio.to_thread(self.commit)
        await self.until(lambda:len(self.calls)>=2,timeout=.15)

    async def test_rollback_does_not_wake(self):
        await self.start()
        await asyncio.to_thread(self.commit,rollback=True)
        await asyncio.sleep(.04)
        self.assertEqual(len(self.calls),1)

    async def test_nested_commit_waits_for_outer(self):
        await self.start()
        with Session(self.engine) as db:
            db.execute(text("select 1"))
            with db.begin_nested():
                idle.mark_after_commit(db,"audit")
            await asyncio.sleep(.04)
            self.assertEqual(len(self.calls),1)
            db.commit()
        await self.until(lambda:len(self.calls)>=2,timeout=.15)

    async def test_nested_then_outer_rollback(self):
        await self.start()
        await asyncio.to_thread(self.commit,nested=True,rollback=True)
        await asyncio.sleep(.04)
        self.assertEqual(len(self.calls),1)

    async def test_signal_during_scan_not_lost(self):
        entered=threading.Event()
        release=threading.Event()
        def cycle():
            self.calls.append("scan")
            if len(self.calls)==1:
                entered.set()
                release.wait(1)
            return False
        await self.start(cycle)
        self.assertTrue(entered.is_set())
        await asyncio.to_thread(self.commit)
        release.set()
        await self.until(lambda:len(self.calls)>=2,timeout=.15)

    async def test_attempted_work_keeps_hot_retry_window(self):
        def cycle():
            self.calls.append("scan")
            return len(self.calls)==1
        await self.start(cycle,warm=.055)
        await self.until(lambda:len(self.calls)>=4,timeout=.12)
        await asyncio.sleep(.07)
        count=len(self.calls)
        await asyncio.sleep(.045)
        self.assertEqual(count,len(self.calls))

    async def test_error_keeps_worker_alive(self):
        def cycle():
            self.calls.append("scan")
            if len(self.calls)==1:
                raise RuntimeError("synthetic database failure")
            return False
        await self.start(cycle,warm=.05)
        await self.until(lambda:len(self.calls)>=3,timeout=.15)
        self.assertFalse(self.task.done())

    async def test_feature_off_does_not_mark(self):
        with patch.dict(os.environ,{"AXS_FINOPS_ADAPTIVE_WORKERS":"0"}):
            with Session(self.engine) as db:
                idle.mark_after_commit(db,"audit")
                self.assertEqual(db.info,{})

    async def test_cancel_removes_signal(self):
        await self.start()
        self.task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.task
        self.assertNotIn("audit",idle._signals)
        self.task=None


if __name__=="__main__":
    unittest.main()
