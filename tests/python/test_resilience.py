"""Adversarial recovery transitions, real SQL isolation and release exit criteria."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
    from sqlalchemy import text
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install paper and test dependencies") from exc

from edgedesk.diagnostics import resilience as suite
from edgedesk.operations import recovery_pg
from edgedesk.operations.outbox import Outbox
from edgedesk.operations.recovery_control import RecoveryControl
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.trading.paper_store import PaperStore, Conflict, database_engine, transaction
from edgedesk.web.paper_api import create_app

URL = "http://127.0.0.1:8787"
BASE = "/api/v1/ops/resilience"


class ControlTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            target = self.enterContext(recovery_pg._new_database(recovery_pg.connection(), False))
            self.enterContext(patch.dict(os.environ, EDGE_PG_DATABASE=target.database))
            engine = database_engine()
        else:
            root = self.enterContext(TemporaryDirectory())
            engine = database_engine(Path(root) / "book.sqlite3")
        self.addCleanup(engine.dispose)
        self.book = PaperStore(engine)
        self.post = PostTradeStore(engine, "demo")
        self.queue = Outbox(engine, "demo")
        self.book.start()
        self.post.start()
        self.queue.start()
        self.control = RecoveryControl(self.book, self.post, self.queue, team=True)
        self.receipt = self.control.checkpoint()

    def decide(self, action, version, actor="maker", key=None, receipt=None):
        return self.control.decide(actor, key or str(version), action, version, "Review last close", receipt)

    def test_fence_rejects_inflight_delivery_and_financial_writes(self):
        claim = self.queue.claim()
        self.assertTrue(claim)
        self.decide("hold", 0, receipt=self.receipt)
        self.assertFalse(self.queue.project(claim))
        self.assertFalse(self.queue.ack(claim))
        self.assertIsNone(self.queue.claim())
        with self.assertRaises(Conflict):
            self.book.submit("no", suite.ORDER)
        with self.assertRaises(Conflict):
            self.post.submit(self.book, "adjust", "adjust", {})
        with self.assertRaises(Conflict):
            self.control.checkpoint()
        self.assertEqual(self.book.read()["revision"], 0)
        self.assertEqual(self.post.read(self.book)["version"], 0)
        second = PaperStore(self.book.engine, "public")
        second.start()
        self.assertTrue(second.submit("other", dict(action="halt", enabled=True))["accepted"])
        self.assertEqual(self.control.status()["phase"], "HELD")

    def test_receipt_and_command_integrity(self):
        changed = dict(self.receipt, evidence=dict(self.receipt["evidence"], revision=3))
        with self.assertRaises(ValueError):
            self.decide("hold", 0, receipt=changed)
        with TemporaryDirectory() as folder:
            with suite._book(Path(folder)/"other.sqlite3") as (_, _, other):
                with self.assertRaises(ValueError):
                    self.decide("hold", 0, receipt=other.checkpoint())
        self.control.startup_hold()
        self.control.startup_hold()
        self.assertEqual(self.control.status()["version"], 1)
        with self.assertRaises(ValueError):
            self.decide("check", 1)
        self.assertEqual(self.decide("check", 1, receipt=self.receipt)["phase"], "REVIEW")
        self.assertTrue(self.decide("check", 1, receipt=self.receipt)["replayed"])
        with self.assertRaises(Conflict):
            self.decide("resume", 2, "checker", key="1")
        with self.assertRaises(Conflict):
            self.decide("resume", 2)
        self.assertEqual(self.decide("return", 2, "checker")["phase"], "HELD")
        with self.assertRaises(Conflict):
            self.decide("check", 3, receipt=self.receipt)
        self.decide("check", 3)
        self.assertEqual(self.decide("resume", 4, "checker")["phase"], "OPEN")
        self.assertTrue(self.book.submit("ok", suite.ORDER)["accepted"])

    def test_competing_reviewers_and_stale_versions(self):
        self.decide("hold", 0, receipt=self.receipt)
        self.decide("check", 1)
        def review(actor):
            try:
                return self.decide("resume", 2, actor, key=actor)["phase"]
            except Conflict:
                return "stale"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(review, ["checker", "second"])), ["OPEN", "stale"])
        self.assertEqual(self.control.status()["version"], 3)

    def test_divergent_history_same_balances(self):
        self.book.submit("first", suite.ORDER)
        with self.assertRaises(Conflict):
            self.decide("hold", 0, receipt=self.receipt)
        self.assertEqual(self.control.status()["phase"], "OPEN")
        target = self.control.checkpoint()
        self.decide("hold", 0, receipt=target)
        with transaction(self.book.engine) as db:
            db.execute(text("UPDATE edge_paper_events SET intent='other' WHERE revision=1"))
        result = self.decide("check", 1)
        self.assertEqual(result["phase"], "BLOCKED")
        self.assertIn("decisions", result["history"][0]["checks"]["differences"])
        with self.assertRaises(Conflict):
            self.decide("resume", 2, "checker")

    def test_recheck_during_approval(self):
        self.decide("hold", 0, receipt=self.receipt)
        self.decide("check", 1)
        with transaction(self.book.engine) as db:
            db.execute(text("UPDATE edge_paper_postings SET amount=amount+1"))
        self.assertEqual(self.decide("resume", 2, "checker")["phase"], "BLOCKED")


class ApiTests(unittest.TestCase):
    def start(self, team=False, held=False):
        folder = self.enterContext(TemporaryDirectory())
        book = PaperStore(database_engine(Path(folder)/"api.sqlite3"))
        self.app = create_app(store=book, run_dashboard=False, team=team, run_close_worker=False,
                              run_experiment_worker=False, run_risk_worker=False, recovery_hold=held)
        self.client = self.enterContext(TestClient(self.app, base_url=URL))
        path = "/api/v1/auth/session" if team else BASE
        self.csrf = self.client.get(path).json()["csrf"]

    def post(self, path, body):
        return self.client.post(path, json=body, headers={"X-Edge-CSRF":self.csrf,
                                "Idempotency-Key":secrets.token_hex(12)})

    def decide(self, action, version, receipt=None):
        return self.post(BASE+"/decision", dict(action=action, version=version,
                         note="Testing account recovery", receipt=receipt))

    def test_personal_explicit_resume_and_metrics(self):
        self.start()
        receipt = self.client.get(BASE+"/receipt").json()
        self.assertEqual(self.client.post(BASE+"/decision", json={}).status_code, 403)
        self.assertEqual(self.decide("hold", 0, receipt).json()["phase"], "HELD")
        self.assertIn("edge_recovery_hold 1", self.client.get("/api/v1/ops/metrics").text)
        self.assertEqual(self.client.get(BASE+"/receipt").status_code, 409)
        self.assertEqual(self.post("/api/v1/paper/order",
            {k:v for k,v in suite.ORDER.items() if k != "action"}).status_code, 409)
        self.assertEqual(self.decide("check", 1).json()["phase"], "REVIEW")
        self.assertEqual(self.decide("resume", 2).json()["phase"], "OPEN")
        self.assertIn("edge_recovery_hold 0", self.client.get("/api/v1/ops/metrics").text)
        self.assertNotIn(receipt["seal"], self.client.get(BASE).text)

    def test_boot_holds_before_dispatch(self):
        self.start(held=True)
        self.assertEqual(self.client.get(BASE).json()["phase"], "HELD")
        self.assertEqual(self.app.state.outbox.overview()["indexed"], 0)
        self.assertEqual(self.decide("check", 1).status_code, 422)

    def test_session_role_and_separation(self):
        self.start(team=True)
        password = secrets.token_urlsafe(24)
        self.app.state.identity.bootstrap("owner", password)
        self.assertEqual(self.client.get(BASE).status_code, 401)
        def login(name):
            response = self.post("/api/v1/auth/login", dict(username=name, password=password))
            self.assertEqual(response.status_code, 200)
        login("owner")
        for name, role in (("viewer", "auditor"), ("reviewer", "risk")):
            self.assertEqual(self.post("/api/v1/auth/users",
                dict(username=name, role=role, password=password)).status_code, 201)
        receipt = self.client.get(BASE+"/receipt").json()
        self.assertEqual(self.decide("hold", 0, receipt).status_code, 200)
        self.assertEqual(self.decide("check", 1).json()["phase"], "REVIEW")
        self.assertEqual(self.decide("resume", 2).status_code, 409)
        self.post("/api/v1/auth/logout", {})
        login("viewer")
        self.assertEqual(self.client.get(BASE).status_code, 200)
        self.assertEqual(self.client.get(BASE+"/receipt").status_code, 403)
        self.assertEqual(self.decide("resume", 2).status_code, 403)
        self.post("/api/v1/auth/logout", {})
        login("reviewer")
        self.assertEqual(self.decide("resume", 2).json()["phase"], "OPEN")


class ReleaseTests(unittest.TestCase):
    def test_complete_scenario_set(self):
        self.assertEqual(set(suite.SCENARIOS),
                         {"rollback","duplicate","stale","mirror","lease","restore","gap","tamper"})
        with patch.dict(suite.SCENARIOS, {}, clear=True):
            self.assertFalse(suite.run()["passed"])

    def test_gate_persists_failure_without_secrets_and_refuses_overwrite(self):
        def fail(path):
            raise RuntimeError("private_value")
        folder = self.enterContext(TemporaryDirectory())
        out = Path(folder)/"report.json"
        with patch.dict(suite.SCENARIOS, {"test": ("Expected failure", fail)}, clear=True), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(suite.main(["--output", str(out)]), 1)
            self.assertNotIn("private_value", out.read_text())
            self.assertFalse(json.loads(out.read_text())["passed"])
            with self.assertRaises(SystemExit):
                suite.main(["--output", str(out)])

    def test_budget_enforced(self):
        scenarios = {"test": ("Timed", lambda _: "completed")}
        with patch.dict(suite.SCENARIOS, scenarios, clear=True), patch.object(
                suite, "monotonic", side_effect=[0, 5, 0, 5]):
            self.assertFalse(suite.run(4)["passed"])
            self.assertTrue(suite.run(5)["passed"])
        for bad in (float("nan"), -1, 0):
            with self.assertRaises(ValueError):
                suite.run(bad)
