"""Exercise crash windows and isolation without touching a user's paper account."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    import alembic
    from sqlalchemy import create_engine, event, select
    from sqlalchemy.schema import CreateSchema, DropSchema
except ImportError as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt to test the risk worker") from exc

from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction
from edgedesk.risk.risk_store import RiskStore, RiskWorker


def command(value=1, pid=None, expected=0):
    return dict(portfolio_id=pid, expected_version=expected, name=f"Scenario {value}",
                payload={"value": value})


class RiskStoreTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_risk_" + uuid4().hex
            with admin.begin() as conn:
                conn.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as conn:
                    conn.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options": "-csearch_path=" + schema})
        else:
            temp = self.enterContext(TemporaryDirectory())
            self.engine = database_engine(Path(temp) / "risk.sqlite3")
        self.addCleanup(self.engine.dispose)
        self.paper = PaperStore(self.engine)
        self.paper.start()
        self.store = self.open_store()

    def open_store(self, source="demo"):
        store = RiskStore(self.engine, source, clock=lambda: self.now, lease_seconds=5)
        store.start()
        return store

    def test_idempotency_replays_original_server_inputs_and_isolation(self):
        before = self.paper.read()
        intent = {"from": "paper"}
        first = self.store.save("x", command(), intent)
        pid = first["portfolio_id"]
        self.assertEqual(self.store.lookup("x", intent), first)
        self.assertEqual(self.store.save("x", command(10), intent), first)
        self.assertEqual(self.store.detail(pid)["payload"], {"value": 1})
        with self.assertRaises(Conflict):
            self.store.save("x", command(20))
        second = self.store.save("y", command(2, pid, 1))
        self.assertEqual(second["version"], 2)
        self.assertEqual(self.store.detail(pid)["payload"], {"value": 2})
        self.assertEqual(self.store.detail(pid, 1)["payload"], {"value": 1})
        result = self.store.overview()
        self.assertEqual(len(result["portfolios"]), 1)
        self.assertEqual(len(result["jobs"]), 2)
        self.assertNotIn("payload", result["jobs"][0])
        self.assertEqual(self.paper.read(), before)

        PaperStore(self.engine, "public").start()
        other = self.open_store("public")
        self.assertIsNone(other.claim())
        self.assertIsNone(other.lookup("x", intent))
        self.assertEqual(other.overview()["jobs"], [])
        with self.assertRaises(ValueError):
            other.detail(pid)
        with self.assertRaises(ValueError):
            other.retry(first["job_id"])
        with self.assertRaises(ValueError):
            other.save("y", command(3, pid, 2))
        self.assertNotEqual(other.save("x", command())["portfolio_id"], pid)
        self.assertFalse(other.complete(self.store.claim(), {"foreign": True}))

    def test_paper_revision_is_checked_under_save_lock_only_for_new_inputs(self):
        snapshot = command()
        snapshot["payload"].update(origin="paper", paper_revision=0)
        first = self.store.save("same", snapshot)
        self.paper.submit("halt", {"action": "halt", "enabled": True})
        self.assertEqual(self.paper.read()["revision"], 1)
        self.assertEqual(self.store.save("same", snapshot), first)
        with self.assertRaises(Conflict):
            self.store.save("stale", snapshot)
        replay = command(pid=first["portfolio_id"], expected=1)
        replay["payload"].update(snapshot["payload"], replay_of=1)
        self.assertEqual(self.store.save("replay", replay)["version"], 2)

    def test_save_and_report_commit_are_atomic(self):
        def interrupt(db, cursor, sql, params, context, many):
            if sql.startswith(("INSERT INTO edge_risk_jobs", "UPDATE edge_risk_jobs")):
                raise RuntimeError("failure before SQL commit")

        event.listen(self.engine, "after_cursor_execute", interrupt)
        try:
            with self.assertRaises(RuntimeError):
                self.store.save("x", command())
        finally:
            event.remove(self.engine, "after_cursor_execute", interrupt)
        self.assertIsNone(self.store.lookup("x", command()))
        self.assertEqual(self.store.overview()["portfolios"], [])
        pid = self.store.save("x", command())["portfolio_id"]
        claim = self.store.claim()
        event.listen(self.engine, "after_cursor_execute", interrupt)
        try:
            with self.assertRaises(RuntimeError):
                self.store.complete(claim, {"result": "partial"})
        finally:
            event.remove(self.engine, "after_cursor_execute", interrupt)
        record = self.store.detail(pid)
        self.assertEqual(record["status"], "running")
        self.assertIsNone(record["report"])
        self.assertTrue(self.store.complete(claim, {"result": "whole"}))

    def test_concurrent_saves_updates_and_claims(self):
        with ThreadPoolExecutor(4) as pool:
            receipts = list(pool.map(lambda _: self.store.save("one", command()), range(8)))
            self.assertTrue(all(r == receipts[0] for r in receipts))
            pid = receipts[0]["portfolio_id"]
            barrier = Barrier(2)

            def update(i):
                barrier.wait(timeout=20)
                try:
                    return self.store.save(str(i), command(i, pid, 1))
                except Conflict:
                    return None

            revised = list(pool.map(update, [2, 3]))
            self.assertEqual(sum(r is not None for r in revised), 1)
            claims = [c for c in pool.map(lambda _: self.store.claim(), range(8)) if c]
            self.assertEqual(len(claims), 2)
            self.assertNotEqual(claims[0].job_id, claims[1].job_id)
        self.assertEqual(self.store.overview()["metrics"]["running"], 2)

    def test_crash_restart_and_stale_worker_fencing(self):
        receipt = self.store.save("new", command())
        initial = self.store.claim()
        self.engine.dispose()
        recovered = self.open_store()
        self.assertIsNone(recovered.claim())
        self.now += 5
        self.assertFalse(self.store.complete(initial, {"result": "expired"}))
        replacement = recovered.claim()
        self.assertNotEqual(initial.token, replacement.token)
        self.assertEqual(replacement.attempts, 2)
        self.assertFalse(self.store.fail(initial))
        self.assertFalse(self.store.complete(initial, {"result": "late"}))
        self.assertTrue(recovered.complete(replacement, {"result": "current"}))
        self.assertFalse(recovered.complete(replacement, {"result": "duplicate"}))
        result = recovered.detail(receipt["portfolio_id"])
        self.assertEqual(result["report"], {"result": "current"})
        self.assertEqual(result["recoveries"], 1)
        self.assertEqual(result["status"], "done")
        self.assertIsNone(recovered.claim())

    def test_bounded_backoff_dead_letter_and_manual_retry(self):
        receipt = self.store.save("bad", command())

        def faulty(payload):
            raise ValueError("PRIVATE DATA must not be logged")

        worker = RiskWorker(self.store, faulty)
        with self.assertRaises(Conflict):
            self.store.retry(receipt["job_id"])
        for delay in (1, 2):
            self.assertTrue(worker.run_once())
            self.assertEqual(self.store.overview()["metrics"]["retry"], 1)
            self.now += delay - .1
            self.assertFalse(worker.run_once())
            self.now += .1
        self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())
        record = self.store.detail(receipt["portfolio_id"])
        self.assertEqual(record["status"], "dead")
        self.assertEqual(record["attempts"], 3)
        self.assertEqual(record["retries"], 2)
        self.assertNotIn("PRIVATE DATA", str(self.store.overview()))
        self.assertNotIn("PRIVATE DATA", str(record))
        self.assertEqual(self.store.retry(receipt["job_id"]), receipt)
        with self.assertRaises(Conflict):
            self.store.retry(receipt["job_id"])
        self.assertTrue(RiskWorker(self.store, lambda x: x).run_once())
        result = self.store.detail(receipt["portfolio_id"])
        self.assertEqual(result["report"], {"value": 1})
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["retries"], 3)
        self.assertIsNone(result["error"])
        with self.assertRaises(Conflict):
            self.store.retry(receipt["job_id"])

    def test_repeated_crashes_and_bad_outputs_do_not_block_next_job(self):
        first = self.store.save("bad", command())
        for _ in range(3):
            self.assertIsNotNone(self.store.claim())
            self.now += 5
        second = self.store.save("next", command(2))
        job = self.store.claim()
        self.assertEqual(job.job_id, second["job_id"])
        self.assertEqual(self.store.detail(first["portfolio_id"])["status"], "dead")
        self.assertEqual(self.store.overview()["metrics"]["recoveries"], 3)
        with self.assertRaises(ValueError):
            self.store.complete(job, {"var": float("nan")})
        self.assertTrue(self.store.complete(job, {"var": 12.3}))

    def test_daemon_wakeup_and_stop(self):
        observed = Event()

        def calculate(data):
            observed.set()
            return dict(result=data["value"])

        worker = RiskWorker(self.store, calculate)
        self.addCleanup(worker.close)
        worker.start()
        self.assertTrue(worker.is_alive())
        receipt = self.store.save("thread", command())
        worker.wake()
        self.assertTrue(observed.wait(10))
        worker.close()
        self.assertFalse(worker.is_alive())
        report = self.store.detail(receipt["portfolio_id"])["report"]
        self.assertEqual(report, {"result": 1})


class MigrationTests(unittest.TestCase):
    def test_upgrade_preserves_existing_ledger_and_intent_history(self):
        with TemporaryDirectory() as folder:
            engine = database_engine(Path(folder) / "existing.sqlite3")
            try:
                # Build a real pre-upgrade account, including an execution, with
                # exactly the Alembic revision shipped before the risk lab.
                old = PaperStore(engine)
                upgrade = alembic.command.upgrade
                # Simulate the original writer only for these 0001 records.
                with patch("edgedesk.trading.paper_store.migrations.upgrade",
                           side_effect=lambda cfg, target: upgrade(cfg, "0001_paper")), \
                        patch("edgedesk.operations.interlock.initialize"), \
                        patch("edgedesk.operations.interlock.require_open"), \
                        patch("edgedesk.operations.financial_events.paper"):
                    old.start()
                    buy = dict(action="order", symbol="INFY", side="BUY", kind="MARKET", qty=2)
                    self.assertTrue(old.submit("prior-fill", buy)["accepted"])
                before = old.read()
                audit = old.reconcile()
                self.assertTrue(audit["ok"])
                engine.dispose()
                new = PaperStore(engine)
                new.start()
                risks = RiskStore(engine, new.source)
                risks.start()
                self.assertEqual(risks.overview()["portfolios"], [])
                risks.save("scenario", command())
                self.assertTrue(new.submit("prior-fill", buy)["replayed"])
                self.assertEqual(new.read(), before)
                self.assertEqual(new.reconcile(), audit)
                from edgedesk.operations.outbox import Outbox
                events = Outbox(engine, new.source)
                events.start()
                self.assertEqual(events.overview()["total"], 2)
                self.assertTrue(events.list_events()["items"][0]["payload"]["historical"])
            finally:
                engine.dispose()


class BacklogTests(unittest.TestCase):
    def test_old_dead_letters_remain_accessible_after_recent_successes(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        PaperStore(engine).start()
        store = RiskStore(engine, "demo", max_attempts=1)
        store.start()
        first = store.save("1", command())
        for i in range(2, 102):
            store.save(str(i), command(i, first["portfolio_id"], i - 1))
        for _ in range(51):
            self.assertTrue(store.fail(store.claim()))
        for _ in range(50):
            self.assertTrue(store.complete(store.claim(), {"valid": True}))
        self.assertTrue(all(row["status"] == "done" for row in store.overview()["jobs"]))
        dead = store.overview(dead_only=True)
        self.assertEqual(dead["metrics"]["dead"], 51)
        self.assertEqual(len(dead["jobs"]), 50)
        self.assertTrue(all(row["status"] == "dead" for row in dead["jobs"]))
        store.retry(dead["jobs"][0]["job_id"])
        self.assertEqual(store.overview(dead_only=True)["jobs"][-1]["job_id"], first["job_id"])

    def test_500_versions_accounted_for_after_interrupted_claim(self):
        # One connection and a simulated clock keep this deterministic. Separate
        # file-backed tests exercise shutdown and concurrent transactions.
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        PaperStore(engine).start()
        before = RiskStore(engine, "demo", clock=lambda: 1000)
        before.start()
        pid = before.save("1", command())["portfolio_id"]
        orphan = before.claim()
        for i in range(2, 501):
            before.save(str(i), command(i, pid, i-1))
        after = RiskStore(engine, "demo", clock=lambda: 1031)
        after.start()
        self.assertEqual(after.overview()["metrics"]["oldest_pending_seconds"], 31)
        worker = RiskWorker(after, lambda x: {"square": x["value"]**2})
        for _ in range(500):
            self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())
        self.assertFalse(before.complete(orphan, {"square": -1}))
        dashboard = after.overview()
        self.assertEqual(len(dashboard["jobs"]), 50)
        self.assertEqual(dashboard["metrics"]["done"], 500)
        self.assertEqual(dashboard["metrics"]["recoveries"], 1)
        self.assertEqual(dashboard["metrics"]["oldest_pending_seconds"], 0)
        self.assertEqual(len(dashboard["portfolios"]), 1)
        v, j = after.versions.c, after.jobs.c
        with transaction(engine, False) as db:
            rows = db.execute(select(v.version, j.report).select_from(
                after.versions.join(after.jobs)).order_by(v.version)).all()
        self.assertEqual([(i, r["square"]) for i, r in rows], [(i, i*i) for i in range(1, 501)])


if __name__ == "__main__":
    unittest.main()
