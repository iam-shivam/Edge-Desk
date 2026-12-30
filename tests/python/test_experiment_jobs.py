"""Reproducible experiments across crashes, account boundaries and request retries."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    import alembic
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.schema import CreateSchema, DropSchema
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt to test experiment jobs") from exc

from edgedesk.backtesting.experiment_api import BASE, Experiment
from edgedesk.backtesting.experiment_store import ExperimentStore, ExperimentWorker, LostLease
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction
from edgedesk.backtesting import replay_data
from edgedesk.backtesting import walkforward

ORIGIN = "http://127.0.0.1:8787"
REQUEST = dict(name="Trend trial", symbols=["INFY"], train=3, test=2, models=["trend", "hold"])


def samples():
    sessions = replay_data.demo("INFY")
    return {"INFY": {day:sessions[day] for day in sorted(sessions)[:9]}}


class ExperimentStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_experiment_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            directory = self.enterContext(TemporaryDirectory())
            self.engine = database_engine(Path(directory) / "research.db")
        self.addCleanup(self.engine.dispose)
        self.paper = PaperStore(self.engine)
        self.paper.start()
        self.before = self.paper.read()
        self.clock = 1000.
        self.store = self.open_store()
        self.config = Experiment(**REQUEST).model_dump(exclude={"name"})
        self.days = samples()

    def open_store(self, source="demo"):
        store = ExperimentStore(self.engine, source, clock=lambda:self.clock, lease_seconds=5,
                                retry_seconds=2, max_attempts=2)
        store.start()
        return store

    def tearDown(self):
        self.assertEqual(self.paper.read(), self.before)
        self.assertTrue(self.paper.reconcile()["ok"])

    def submit(self):
        return self.store.enqueue("request", REQUEST["name"], self.config, lambda:self.days)["id"]

    def test_idempotent_submit_and_atomic_claim(self):
        peers = [self.store, self.open_store()]
        barrier = Barrier(4)

        def enqueue(i):
            barrier.wait(timeout=30)
            return peers[i % 2].enqueue("request", REQUEST["name"], self.config, lambda:self.days)

        with ThreadPoolExecutor(4) as pool:
            receipts = list(pool.map(enqueue, range(4)))
            claims = list(pool.map(lambda client:client.claim(), peers))
        self.assertEqual(len(set(r["id"] for r in receipts)), 1)
        self.assertEqual(sum(c is not None for c in claims), 1)
        self.assertEqual(len(self.store.recent()), 1)
        with self.assertRaises(Conflict):
            self.store.enqueue("request", "Mismatch", self.config, lambda: {})

    def test_crash_resume_and_frozen_rerun(self):
        run_id = self.submit()
        lease = self.store.claim()
        payload, checkpoint = self.store.load(lease)
        self.assertIsNone(checkpoint)
        partials = []
        expected = walkforward.calculate(payload, progress=partials.append)
        self.store.record(lease, partials[0])
        self.days.clear()
        self.assertEqual(self.submit(), run_id)
        self.engine.dispose()
        self.clock += 6
        restarted = self.open_store()
        resumed = []

        def calculate(payload, checkpoint, progress):
            resumed.append(deepcopy(checkpoint))
            return walkforward.calculate(payload, checkpoint, progress)

        self.assertTrue(ExperimentWorker(restarted, calculate).run_once())
        result = self.store.detail(run_id)
        self.assertEqual(resumed, partials[:1])
        self.assertEqual(result["report"], expected)
        self.assertEqual((result["status"], result["completed"], result["recoveries"],
                          result["attempts"]), ("completed", 3, 1, 2))
        with self.assertRaises(LostLease):
            self.store.record(lease, partials[1])
        rerun = restarted.control("again", run_id, "rerun")["id"]
        self.assertEqual(restarted.control("again", run_id, "rerun"), {"id":rerun})
        self.assertNotEqual(rerun, run_id)
        self.assertTrue(ExperimentWorker(restarted).run_once())
        second = restarted.detail(rerun)
        self.assertEqual(second["parent_id"], run_id)
        for key in ("digest", "report", "report_digest"):
            self.assertEqual(result[key], second[key])
        with transaction(self.engine, False) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(self.store.inputs)), 1)

    def test_cancel_fences_worker_and_request_replay(self):
        run_id = self.submit()
        lease = self.store.claim()
        self.clock += 4
        self.store.control("cancel", run_id, "cancel")
        self.assertEqual(self.store.detail(run_id)["status"], "cancelled")
        with self.assertRaises(LostLease):
            self.store.fail(lease)
        self.store.control("resume", run_id, "retry")
        self.store.control("cancel", run_id, "cancel")
        self.assertEqual(self.store.detail(run_id)["status"], "queued")
        with self.assertRaises(Conflict):
            self.store.control("resume", run_id, "cancel")

    def test_failure_backoff_exhaustion_and_manual_recovery(self):
        def fail(*args, **kwargs):
            raise ValueError("private details")
        worker = ExperimentWorker(self.store, fail)
        run_id = self.submit()
        self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())
        self.assertEqual(self.store.detail(run_id)["status"], "retry")
        self.clock += 2
        self.assertTrue(worker.run_once())
        result = self.store.detail(run_id)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("private details", str(result))
        self.store.control("retry", run_id, "retry")
        self.assertTrue(ExperimentWorker(self.store).run_once())
        self.assertEqual(self.store.detail(run_id)["status"], "completed")

    def test_integrity_failures_and_source_isolation(self):
        run_id = self.submit()
        PaperStore(self.engine, "public").start()
        other = self.open_store("public")
        self.assertEqual(other.recent(), [])
        self.assertIsNone(other.claim())
        with self.assertRaises(LookupError):
            other.detail(run_id)
        with self.assertRaises(LookupError):
            other.control("requeue", run_id, "rerun")
        with transaction(self.engine) as db:
            db.execute(self.store.inputs.update().values(payload={"version": -1}))
        self.assertTrue(ExperimentWorker(self.store).run_once())
        self.assertEqual(self.store.detail(run_id)["status"], "failed")
        with transaction(self.engine) as db:
            db.execute(self.store.runs.update().values(report={"tampered": True}))
        with self.assertRaises(Conflict):
            self.store.detail(run_id)


class UpgradeTests(unittest.TestCase):
    def test_upgrade_existing_paper_positions_and_archive(self):
        from datetime import datetime
        from alembic import command
        from edgedesk.market.research import IST
        from edgedesk.backtesting.replay_api import ReplayLibrary
        from edgedesk.backtesting import market_replay
        from edgedesk.settlement.posttrade_store import PostTradeStore

        folder = self.enterContext(TemporaryDirectory())
        engine = database_engine(Path(folder) / "prior.db")
        self.addCleanup(engine.dispose)
        stamp = datetime(2025, 2, 14, 10, tzinfo=IST)
        book = PaperStore(engine, clock=lambda: stamp)
        upgrade = command.upgrade
        # The 0003 producer predates the SQL outbox. Disable publication only
        # while seeding this legacy fixture. The real upgrade must index it.
        with patch.object(command, "upgrade", side_effect=lambda cfg, rev: upgrade(cfg, "0003_replay")), \
                patch("edgedesk.operations.interlock.initialize"), \
                patch("edgedesk.operations.interlock.require_open"), \
                patch("edgedesk.operations.financial_events.paper"):
            book.start()
            book.submit("before", dict(action="order", symbol="INFY", side="BUY", qty=2, kind="MARKET"))
        before = book.read()
        archives = ReplayLibrary(engine, "demo")
        archives.start()
        day = "2025-02-14"
        bars = replay_data.demo("INFY")[day]
        plan = dict(cursor=7, commands=[], model="hold", quantity=2,
                    stress=market_replay.STRESS, settings=market_replay.DEFAULTS)
        saved = archives.save(dict(symbol="INFY", day=day, origin="demo", bars=bars),
                              plan, market_replay.frame(bars, **plan))
        book.start()
        book.start()
        self.assertEqual(book.read(), before)
        from edgedesk.operations.outbox import Outbox
        outbox = Outbox(engine, "demo")
        outbox.start()
        self.assertEqual(outbox.overview()["total"], 2)
        self.assertTrue(all(e["payload"]["historical"] for e in outbox.list_events()["items"]))
        reopened = ReplayLibrary(engine, "demo")
        reopened.start()
        self.assertEqual(reopened.restore(saved["id"])["plan"], plan)
        delivery = PostTradeStore(engine, "demo")
        delivery.start()
        self.assertEqual(delivery.read(book)["summary"]["pending"], 1)
        queue = ExperimentStore(engine, "demo")
        queue.start()
        self.assertEqual(queue.recent(), [])


class ExperimentApiTests(unittest.TestCase):
    def setUp(self):
        from edgedesk.web.paper_api import create_app
        base = self.enterContext(TemporaryDirectory())
        engine = database_engine(Path(base) / "research.db")
        self.addCleanup(engine.dispose)
        self.book = PaperStore(engine, "public")
        app = create_app(source="public", store=self.book, run_dashboard=False,
                         run_risk_worker=False, run_experiment_worker=False)
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.app = app
        self.before = self.book.read()
        info = self.client.get(BASE).json()
        self.headers = {"Origin":ORIGIN, "X-Edge-CSRF":info["csrf"]}
        self.assertEqual(len(info["demo"]["INFY"]), 30)
        self.assertFalse(info["worker"])

    def tearDown(self):
        self.assertEqual(self.book.read(), self.before)

    def post(self, path, data, key, expected=202):
        response = self.client.post(BASE + path, json=data, headers=self.headers | {"Idempotency-Key":key})
        self.assertEqual(response.status_code, expected, response.text[:200])
        return response.json()

    def test_scanner_freeze_and_controls(self):
        config = dict(REQUEST, source="scanner")
        self.post("", config, "start", 422)
        source = samples()
        self.app.state.replay.feed = source
        receipt = self.post("", config, "start")
        path = "/" + str(receipt["id"])
        self.assertEqual(self.client.get(BASE+path+"/audit").status_code, 409)
        self.app.state.replay.feed = {}
        self.assertEqual(self.post("", config, "start"), receipt)
        self.post("", dict(config, quantity=20), "start", 409)
        self.post(path + "/cancel", {}, "cancel")
        self.post(path + "/retry", {}, "resume")
        self.assertTrue(self.app.state.experiment_worker.run_once())
        self.post(path + "/cancel", {}, "too_late", 409)
        saved = self.client.get(BASE + path).json()
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["days"], 9)
        self.assertEqual(saved["report"]["summary"], saved["summary"])
        audit = self.client.get(BASE+path+"/audit").json()
        self.assertTrue(audit["ok"], audit)
        self.assertEqual(audit["fills"], saved["summary"]["fills"])
        self.assertEqual(self.client.get(BASE+"/2147483647/audit").status_code, 404)
        self.assertNotIn("sessions", saved)
        public = self.client.get(BASE).json()["runs"][0]
        self.assertNotIn("report", public)
        self.assertNotIn("token", public)
        duplicate = self.post(path + "/rerun", {}, "again")
        self.assertNotEqual(duplicate["id"], receipt["id"])

    def test_strict_validation(self):
        self.assertEqual(self.client.get(BASE + "/9").status_code, 404)
        self.assertEqual(self.client.post(BASE, json=REQUEST).status_code, 403)
        self.assertEqual(self.client.post(BASE, json=REQUEST, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post(BASE + "/1/cancel", json={}).status_code, 403)
        for invalid in ({"symbols":["INFY", "INFY"]}, {"symbols":["ZZZZ"]}, {"models":["hold", "hold"]},
                        {"settings":{}}, {"train":29, "test":3}, {"quantity":True}, {"name":"   "},
                        {"sessions":{}}, {"source":"live"}):
            self.post("", REQUEST | invalid, "bad", 422)
        self.assertEqual(self.client.get(BASE).json()["runs"], [])


if __name__ == "__main__":
    unittest.main()
