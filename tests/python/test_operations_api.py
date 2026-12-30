"""Producer atomicity, upgrade from Phase 3F.2, RBAC and tracing across the HTTP stack."""
from datetime import datetime
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    import argon2
    import jwt
    from alembic import command
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.schema import CreateSchema, DropSchema
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install the optional Paper Desk requirements") from exc

from edgedesk.settlement.approval_store import ApprovalStore
from edgedesk.accounts.identity_store import IdentityStore
from edgedesk.operations.operations_api import BASE
from edgedesk.operations.outbox import Outbox
from edgedesk.web.paper_api import create_app, IST
from edgedesk.trading.paper_store import PaperStore, database_engine, transaction
from edgedesk.settlement.posttrade_store import PostTradeStore

URL = "http://127.0.0.1:8787"
STAMP = datetime(2025, 2, 14, 11, 15, tzinfo=IST)
ADJUSTMENT = dict(amount=-50000, as_of="2025-02-14", reason="Private reconciliation note", version=0, revision=0)
ORDER = dict(action="order", symbol="INFY", side="BUY", qty=1, kind="MARKET")


def database(test, postgres=False):
    if postgres:
        admin = database_engine()
        test.addCleanup(admin.dispose)
        test.assertEqual(admin.dialect.name, "postgresql")
        schema = "test_ops_" + uuid4().hex
        with admin.begin() as db:
            db.execute(CreateSchema(schema))

        def cleanup():
            with admin.begin() as db:
                db.execute(DropSchema(schema, cascade=True))

        test.addCleanup(cleanup)
        engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
    else:
        temp = test.enterContext(TemporaryDirectory())
        engine = database_engine(Path(temp) / "app.sqlite3")
    test.addCleanup(engine.dispose)
    return engine


def drain(queue):
    for _ in range(25):
        if not queue.process_one():
            return
    raise AssertionError("Outbox did not drain")


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = database(self, os.getenv("EDGE_TEST_PG") == "1")
        self.book = PaperStore(self.db, clock=lambda:STAMP)
        self.settlement = PostTradeStore(self.db, "demo")
        self.queue = Outbox(self.db, "demo")

    def test_upgrade_preserves_old_balances_and_approval_links_once(self):
        upgrade = command.upgrade
        # Revision 0007 predates both the publisher and the recovery interlock.
        with patch("edgedesk.trading.paper_store.migrations.upgrade", lambda cfg, rev:upgrade(cfg, "0007_approvals")), \
                patch("edgedesk.operations.interlock.initialize"), \
                patch("edgedesk.operations.interlock.require_open"), \
                patch("edgedesk.operations.outbox.enqueue"):
            self.book.start()
            self.settlement.start()
            identity = IdentityStore(self.db, "demo", secrets.token_bytes(48))
            identity.start()
            with transaction(self.db) as db:
                db.execute(identity.users.insert(), [
                    dict(account="demo", id=i, username=u, role=r, enabled=True, created=1, password_hash="unused")
                    for i,u,r in [(1,"requester","admin"),(2,"reviewer","risk")]])
            approvals = ApprovalStore(self.db, "demo")
            approvals.start()
            cmd = dict(operation="adjust", revision=0, version=0, payload=ADJUSTMENT)
            context = self.book, self.settlement, identity
            request = approvals.propose(*context, 1, "create", cmd)["item"]
            approvals.decide(*context, 2, "approve", request["id"], "approve")
            self.book.submit("old", ORDER)
            before = self.book.read(), self.settlement.read(self.book)
        self.book.start()
        self.book.start()
        self.queue.start()
        drain(self.queue)
        events = self.queue.list_events()["items"]
        self.assertEqual(len(events), 5)
        self.assertTrue(all(e["payload"]["historical"] for e in events))
        lookup = {e["kind"]:e for e in events}
        posting = lookup["settlement.adjust"]
        self.assertEqual(posting["actor"], "reviewer")
        self.assertEqual(posting["trace_id"], lookup["approval.approved"]["trace_id"])
        self.assertNotEqual(posting["trace_id"], lookup["approval.proposed"]["trace_id"])
        self.assertEqual(before, (self.book.read(), self.settlement.read(self.book)))
        self.assertEqual(self.queue.overview()["cash"], dict(
            paper=before[0]["account"]["summary"]["cash"], settlement=-50000))
        self.book.submit("new", dict(action="halt", enabled=True))
        self.assertNotIn("historical", self.queue.list_events()["items"][0]["payload"])

    def test_enqueue_failure_rolls_back_both_books(self):
        self.book.start()
        self.settlement.start()
        self.queue.start()
        before = self.book.read(), self.settlement.read(self.book)
        with patch("edgedesk.operations.outbox.enqueue", side_effect=RuntimeError("publisher not available")):
            with self.assertRaises(RuntimeError):
                self.book.submit("simulate", ORDER)
            with self.assertRaises(RuntimeError):
                self.settlement.submit(self.book, "adjust", "adjust", ADJUSTMENT)
        self.assertEqual(before, (self.book.read(), self.settlement.read(self.book)))
        self.assertEqual(self.queue.overview()["total"], 1)
        self.assertTrue(self.book.reconcile()["ok"])

    def test_cash_is_not_double_counted_when_reserving_or_retrying(self):
        self.book.start()
        self.queue.start()
        amount = self.book.read()["account"]["summary"]["cash"]
        limit = dict(ORDER, kind="LIMIT", price=100000)
        result = self.book.submit("one", limit)
        self.assertTrue(result["accepted"])
        self.assertTrue(self.book.submit("one", limit)["replayed"])
        self.book.submit("two", dict(action="cancel", order_id=result["receipt"]["order_id"]))
        self.assertFalse(self.book.submit("three", dict(ORDER, qty=1000000))["accepted"])
        drain(self.queue)
        self.assertEqual(self.queue.overview()["indexed"], 4)
        self.assertEqual(self.queue.overview()["cash"]["paper"], amount)
        self.assertEqual(self.book.read()["account"]["summary"]["cash"], amount)


class OperationsApiTests(unittest.TestCase):
    def launch(self, team=False, worker=False):
        engine = database(self)
        self.book = PaperStore(engine, clock=lambda:STAMP)
        app = create_app(store=self.book, team=team, run_dashboard=False,
                         run_risk_worker=False, run_experiment_worker=False, run_outbox_worker=worker)
        self.app = app
        self.client = self.enterContext(TestClient(app, base_url=URL))
        self.queue = app.state.outbox
        if team:
            self.password = secrets.token_urlsafe(24)
            app.state.identity.bootstrap("owner", self.password)
            self.csrf = self.client.get("/api/v1/auth/session").json()["csrf"]
        else:
            self.csrf = self.client.get(BASE+"/overview").json()["csrf"]

    def post(self, path, data, status=200, key=None):
        result = self.client.post(path, json=data, headers={
            "Idempotency-Key":key or uuid4().hex, "X-Edge-CSRF":self.csrf})
        self.assertEqual(result.status_code, status, result.text[:150])
        return result

    def login(self, name):
        self.post("/api/v1/auth/login", dict(username=name, password=self.password))

    def test_monitor_personal_recovery_and_metrics(self):
        self.launch()
        for asset in ("/reliability.js","/reliability.css"):
            self.assertEqual(self.client.get(asset).status_code, 200)
        raw = self.client.get(BASE+"/overview").json()
        self.assertIn("disabled", raw["alerts"][0]["message"])
        self.assertEqual(raw["outbox"]["total"], 1)
        result = self.post("/api/v1/paper/halt", {"enabled":True}, key="never_expose_this")
        trace = result.headers["x-trace-id"]
        self.assertRegex(trace, "^[0-9a-f]{32}$")
        drain(self.queue)
        page = self.client.get(BASE+"/events?trace_id="+trace).json()
        self.assertEqual(len(page["items"]), 1)
        item = page["items"][0]
        self.assertEqual((item["kind"], item["actor"]), ("paper.halt", "personal"))
        self.assertNotIn("never_expose_this", str(item))
        path = BASE+"/events/"+item["event_id"]
        data = dict(note="Review projection after maintenance")
        self.assertEqual(self.client.post(path+"/replay", json=data).status_code, 403)
        self.post(path+"/retry", data, 409)
        self.post(path+"/replay", dict(note=" "), 422)
        self.post(path+"/replay", data, key="try_again")
        self.assertTrue(self.post(path+"/replay", data, key="try_again").json()["replayed"])
        self.post(path+"/replay", dict(note="A different request"), 409, key="try_again")
        drain(self.queue)
        info = self.client.get(path).json()
        self.assertEqual(info["duplicates"], 1)
        self.assertEqual(self.book.read()["revision"], 1)
        for query in ("limit=101","before=-1","trace_id=unsafe","status=unknown"):
            self.assertEqual(self.client.get(BASE+"/events?"+query).status_code, 422)
        metrics = self.client.get(BASE+"/metrics")
        self.assertTrue(metrics.headers["content-type"].startswith("text/plain"))
        for label in ("edge_http_requests_total", "edge_outbox_delivered", "edge_outbox_duplicates"):
            self.assertIn(label, metrics.text)
        for secret in (self.csrf, trace, item["event_id"], data["note"], "never_expose_this"):
            self.assertNotIn(secret, metrics.text)

    def test_recovery_after_delivery_failure(self):
        self.launch()
        self.queue.max_attempts = 1
        claim = self.queue.claim()
        self.queue.fail(claim, RuntimeError("private driver detail"))
        info = self.client.get(BASE+"/overview").json()
        self.assertEqual(info["outbox"]["counts"]["dead"], 1)
        self.assertIn("critical", [a["severity"] for a in info["alerts"]])
        event = self.client.get(BASE+"/events?status=dead").json()["items"][0]
        self.assertNotIn("private driver detail", str(event))
        self.post(BASE+"/events/"+event["event_id"]+"/retry", dict(note="Restored audit index"))
        drain(self.queue)
        self.assertEqual(self.queue.overview()["counts"]["delivered"], 1)
        self.assertEqual(self.book.read()["revision"], 0)

    def test_team_visibility_and_tracing_decision_to_cash(self):
        self.launch(team=True)
        pages = [BASE + p for p in ("/overview","/events","/metrics")]
        for p in pages:
            self.assertEqual(self.client.get(p).status_code, 401)
        self.login("owner")
        for role in ("risk", "auditor", "trader", "analyst"):
            self.post("/api/v1/auth/users", dict(username=role, role=role, password=self.password), 201)
        request = self.post("/api/v1/approvals", dict(operation="adjust", payload=ADJUSTMENT))
        self.assertEqual(self.queue.overview()["total"], 2)  # opening and proposal only
        self.login("risk")
        path = "/api/v1/approvals/" + str(request.json()["item"]["id"]) + "/approve"
        result = self.post(path, dict(note="Internal approval note"), key="review")
        self.post(path, dict(note="Internal approval note"), key="review")
        drain(self.queue)
        trace = result.headers["x-trace-id"]
        events = self.client.get(BASE+"/events?trace_id="+trace).json()["items"]
        self.assertEqual({e["kind"] for e in events}, {"settlement.adjust", "approval.approved"})
        self.assertTrue(all(e["actor"]=="risk" for e in events))
        self.assertNotIn("Internal approval note", str(events))
        self.assertNotIn(ADJUSTMENT["reason"], str(events))
        self.assertEqual(self.queue.overview()["cash"]["settlement"], -50000)
        event_path = BASE+"/events/"+events[0]["event_id"]
        self.login("auditor")
        for p in pages+[event_path]:
            self.assertEqual(self.client.get(p).status_code, 200)
        self.post(event_path+"/replay", dict(note="Check recovery"), 403)
        for role in ("analyst","trader"):
            self.login(role)
            for p in pages+[event_path]:
                self.assertEqual(self.client.get(p).status_code, 403)
        self.assertEqual(self.queue.overview()["total"], 4)


if __name__ == "__main__":
    unittest.main()
