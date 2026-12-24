"""Deterministic per-book close tests. No exchange connection or system clock changes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    from sqlalchemy import create_engine, text
    from sqlalchemy.schema import CreateSchema, DropSchema
    from edgedesk.settlement.daily_close import DailyClose
    from edgedesk.accounts.identity_store import IdentityStore
    from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine
    from edgedesk.settlement.posttrade_store import PostTradeStore
    from edgedesk.market.research import IST
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt to test daily close") from exc


class DailyCloseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, EDGE_EOD_AUDIT="0"))
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_close_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            folder = self.enterContext(TemporaryDirectory())
            self.engine = database_engine(Path(folder) / "book.sqlite3")
        self.addCleanup(self.engine.dispose)
        self.now = datetime(2025, 2, 14, 10, 15, tzinfo=IST)
        self.book = PaperStore(self.engine, clock=lambda:self.now)
        self.book.start()
        self.service = self.open()
        self.post = self.service.settlement

    def open(self, book=None, identity=None):
        book = book or self.book
        post = PostTradeStore(self.engine, book.source)
        post.start()
        service = DailyClose(book, post, identity, lease_seconds=30, retry_seconds=5, max_attempts=2)
        service.start()
        return service

    def trade(self):
        order = dict(action="order", symbol="INFY", side="BUY", qty=1, kind="MARKET")
        self.assertTrue(self.book.submit("purchase", order)["accepted"])

    def begin(self):
        self.trade()
        self.service.configure(None, "enable", 0, True, "Close audit")
        self.now = self.now.replace(hour=16, minute=0)

    def job(self):
        return self.service.overview()["jobs"][0]

    def receipts(self):
        with self.engine.connect() as db:
            return db.scalar(text("SELECT count(*) FROM edge_outbox_events "
                                  "WHERE account='demo' AND kind='settlement.audit'"))

    def test_opt_in_cutoff_persistence_and_source_boundary(self):
        self.assertFalse(self.service.run_once())
        self.assertEqual(self.service.overview()["jobs"], [])
        with patch.dict(os.environ, EDGE_EOD_AUDIT="1"):
            self.assertTrue(self.post.read(self.book)["eod_enabled"])
            disabled = self.service.configure(None, "off", 0, False, "Defer close")
            self.assertFalse(disabled["enabled"])
            self.assertFalse(self.open().overview()["enabled"])
            self.assertFalse(self.post.read(self.book)["eod_enabled"])
            self.assertEqual(self.service.configure(None, "off", 0, False, "Defer close"), disabled)
            with self.assertRaises(Conflict):
                self.service.configure(None, "off", 1, True, "Reused intent")
            with self.assertRaises(Conflict):
                self.service.configure(None, "outdated", 0, True, "Stale policy")
        self.service.configure(None, "on", 1, True, "Enable daily audit")
        self.assertFalse(self.service.run_once())
        self.assertEqual(self.job()["status"], "pending")
        other = PaperStore(self.engine, "public", lambda:self.now)
        other.start()
        self.assertFalse(self.open(other).overview()["enabled"])
        with self.assertRaises(ValueError):
            DailyClose(other, self.post)
        self.trade()
        self.now = self.now.replace(hour=15, minute=59)
        self.assertFalse(self.service.run_once())
        self.now += timedelta(minutes=1)
        before = self.book.read()
        self.assertTrue(self.open().run_once())
        self.assertFalse(self.service.run_once())
        self.assertTrue(self.job()["audit_ok"])
        self.assertEqual(self.job()["audit_version"], 1)
        self.assertEqual(self.receipts(), 1)
        self.assertEqual(self.book.read(), before)
        self.assertEqual(self.post.read(self.book)["summary"]["settled"], 0)

    def test_environment_disable_breaks_the_observation_window(self):
        with patch.dict(os.environ, EDGE_EOD_AUDIT="1"):
            self.assertFalse(self.open().run_once())
            self.assertEqual(self.job()["status"], "pending")
        paused = self.open().overview()
        self.assertFalse(paused["enabled"])
        self.assertEqual(paused["jobs"][0]["status"], "skipped")
        self.now += timedelta(days=4)
        self.assertEqual(self.open().overview()["jobs"], paused["jobs"])
        with patch.dict(os.environ, EDGE_EOD_AUDIT="1"):
            self.assertFalse(self.open().run_once())
            jobs = self.open().overview()["jobs"]
            self.assertEqual([(r["date"], r["status"]) for r in jobs],
                             [("2025-02-18", "pending"), ("2025-02-14", "skipped")])
            self.service.configure(None, "enabled", 0, True, "Keep active")
        self.assertTrue(self.open().overview()["enabled"])

    def test_concurrent_claim_expiry_and_restart_after_commit(self):
        self.begin()
        first = self.service.claim()
        self.assertIsNone(self.open().claim())
        self.now += timedelta(seconds=31)
        clients = [self.open(), self.open()]
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [r for r in pool.map(lambda client:client.claim(), clients) if r]
        self.assertEqual(len(winners), 1)
        second = winners[0]
        self.assertFalse(self.service.execute(first))
        self.assertTrue(self.service.execute(second))
        self.assertFalse(self.service.complete(first))
        self.assertEqual(self.job()["status"], "running")
        # Simulate process loss after the journal and outbox commit, before ack.
        self.now += timedelta(seconds=31)
        self.assertFalse(self.open().run_once())
        self.assertFalse(self.service.complete(second))
        self.assertEqual(self.job()["status"], "completed")
        self.assertEqual(self.job()["attempts"], 2)
        self.assertEqual(self.receipts(), 1)
        self.assertEqual(self.post.read(self.book)["version"], 1)

    def test_transaction_failure_backoff_and_manual_retry(self):
        self.begin()
        private = "SQL driver credentials must never be displayed"
        with patch("edgedesk.operations.financial_events.settlement", side_effect=RuntimeError(private)):
            self.assertFalse(self.service.run_once())
            self.assertEqual(self.job()["status"], "retry")
            self.assertIsNone(self.service.claim())
            self.now += timedelta(seconds=5)
            self.assertFalse(self.service.run_once())
        self.assertEqual(self.job()["status"], "failed")
        self.assertTrue(self.job()["can_retry"])
        self.assertNotIn(private, str(self.service.overview()))
        self.assertEqual(self.post.read(self.book)["version"], 0)
        self.assertEqual(self.receipts(), 0)
        args = (None, "retry", self.job()["date"], self.job()["version"], "Restored storage")
        self.service.retry(*args)
        with self.assertRaises(Conflict):
            self.service.retry(None, "stale", *args[2:])
        self.assertTrue(self.open().run_once())
        result = self.service.retry(*args)
        self.assertEqual(result["jobs"][0]["status"], "completed")
        self.assertEqual(result["history"][0]["reason"], "Restored storage")
        self.assertEqual(len(result["history"]), 2)
        self.assertEqual(self.receipts(), 1)

    def test_disable_and_lease_loss_fence_uncommitted_work(self):
        self.begin()
        old = self.service.claim()
        self.service.configure(None, "pause", 1, False, "Operator pause")
        self.service.configure(None, "resume", 2, True, "Operator resume")
        self.assertFalse(self.service.execute(old))
        original = self.post.submit_in

        def slow(*args):
            result = original(*args)
            self.now += timedelta(seconds=31)
            return result

        with patch.object(self.post, "submit_in", side_effect=slow):
            self.assertFalse(self.service.run_once())
        self.assertEqual(self.receipts(), 0)
        self.assertEqual(self.post.read(self.book)["version"], 0)
        self.assertTrue(self.open().run_once())
        self.assertEqual(self.receipts(), 1)

    def test_calendar_gap_marks_missed_and_never_backdates_audit(self):
        self.trade()
        self.post.submit(self.book, "nontrading", "calendar", dict(
            revision=1, version=0, as_of="2025-02-14", holidays=["2025-02-17"]))
        self.service.configure(None, "on", 0, True, "Daily audit")
        self.now = self.now.replace(day=19, hour=16)
        self.assertTrue(self.open().run_once())
        view = self.service.overview()
        self.assertEqual([(j["date"], j["status"]) for j in view["jobs"]],
                         [("2025-02-19", "completed"), ("2025-02-18", "missed"), ("2025-02-14", "missed")])
        self.assertEqual(self.receipts(), 1)
        self.assertEqual(self.post.read(self.book)["events"][0]["as_of"], "2025-02-19")
        self.assertEqual(view["next_due"], "2025-02-20T16:00:00+05:30")

    def test_no_activity_then_late_fill_and_unacknowledged_day_rollover(self):
        self.service.configure(None, "on", 0, True, "Daily audit")
        self.now = self.now.replace(hour=16)
        self.assertFalse(self.service.run_once())
        self.assertEqual(self.job()["status"], "skipped")
        self.assertEqual(self.receipts(), 0)
        self.trade()
        self.now += timedelta(minutes=1)
        self.assertTrue(self.service.execute(self.service.claim()))
        self.now = self.now.replace(day=15, hour=9)
        self.assertFalse(self.open().run_once())
        self.assertEqual([r["status"] for r in self.service.overview()["jobs"]], ["skipped", "completed"])
        self.assertEqual(self.receipts(), 1)

    def test_operator_requires_current_role_and_session(self):
        try:
            import argon2
            import jwt
        except ImportError:
            if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
                raise
            self.skipTest("Install team authentication dependencies")
        users = IdentityStore(self.engine, "demo", secrets.token_bytes(48))
        users.start()
        pw = secrets.token_urlsafe(20)
        users.bootstrap("owner", pw)
        admin = users.login("owner", pw)["user"]
        service = self.open(identity=users)
        service.configure(admin, "enable", 0, True, "Audit needed")
        users.create(admin, "trader", pw, "trader")
        trader = users.login("trader", pw)["user"]
        for principal in (None, trader, dict(admin, key_id=3), dict(admin, session_id="expired")):
            with self.assertRaises(PermissionError):
                service.configure(principal, "off", 1, False, "Pause audit")
        self.assertEqual(service.overview()["history"][0]["actor"], "owner")
