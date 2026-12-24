"""Disposable approval, isolation, retry and financial rollback tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from uuid import uuid4

try:
    import argon2
    import jwt
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, event
    from sqlalchemy.schema import CreateSchema, DropSchema
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for approval tests") from exc

from edgedesk.settlement.approval_api import BASE, Proposal
from edgedesk.settlement.approval_store import ApprovalStore, Denied, Missing
from edgedesk.accounts.identity_store import IdentityStore
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.market.research import IST


FRIDAY = datetime(2025, 2, 14, 10, 20, tzinfo=IST)
MONDAY = "2025-02-17"
LIMITS = dict(max_order=2000000, max_symbol=4500000, max_gross=8000000, daily_loss=150000)
CORRECTION = dict(amount=-450, reason="Correct simulated fee")
ORIGIN = "http://127.0.0.1:8787"


class ApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_approval_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            self.engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "paper.db")
        self.addCleanup(self.engine.dispose)
        self.book = PaperStore(self.engine, clock=lambda:FRIDAY)
        self.book.start()
        self.delivery = PostTradeStore(self.engine, "demo")
        self.delivery.start()
        self.identity = IdentityStore(self.engine, "demo", secrets.token_bytes(32))
        self.identity.start()
        # Non-login test principals. HTTP tests exercise real passwords and cookies.
        with transaction(self.engine) as db:
            db.execute(self.identity.users.insert(), [
                dict(account="demo", id=i, username=f"staff{i}", role=role, password_hash="unusable",
                     enabled=True, created=1.0)
                for i, role in enumerate(("admin","risk","trader","analyst","auditor","risk"), 1)])
        self.store = self.new_store()
        self.context = self.book, self.delivery, self.identity

    def new_store(self):
        store = ApprovalStore(self.engine, "demo")
        store.start()
        return store

    def command(self, op="adjust", payload=None):
        report = self.delivery.read(self.book)
        revision = report["revision"]
        if op == "limits":
            item = dict(operation=op, revision=revision, payload=payload or LIMITS)
        else:
            data = dict(revision=revision, version=report["version"], as_of=report["as_of"])
            item = dict(operation=op, payload=data | (CORRECTION if payload is None else payload))
        return Proposal(**item).normalized()

    def propose(self, uid=1, op="adjust", payload=None):
        return self.store.propose(*self.context, uid, uuid4().hex, self.command(op,payload))["item"]

    def decide(self, p, decision="approve", uid=2, *, note="", key=None):
        return self.store.decide(*self.context, uid, key or uuid4().hex, p["id"], decision, note)

    def test_roles_notes_and_denials_leave_both_books_untouched(self):
        before = self.book.read(), self.delivery.read(self.book)
        for uid in (3,4,5):
            with self.assertRaises(Denied):
                self.propose(uid)
        with self.assertRaises(Denied):
            self.store.listing(*self.context, 4)
        p = self.propose()
        self.assertEqual(p["status"], "PENDING")
        for uid, decision in ((1,"approve"), (1,"reject"), (3,"approve"), (2,"cancel")):
            with self.assertRaises(Denied):
                self.decide(p, decision, uid=uid, note="Not permitted")
        with self.assertRaises(ValueError):
            self.decide(p, "reject")
        rejected = self.decide(p, "reject", note="Fee already accounted for")["item"]
        self.assertEqual(rejected["checker"], "staff2")
        self.assertEqual(rejected["status"], "REJECTED")
        with self.assertRaises(Conflict):
            self.decide(p)
        other = self.propose()
        self.assertEqual(self.decide(other, "cancel", uid=1)["item"]["status"], "CANCELLED")
        self.assertEqual(before, (self.book.read(), self.delivery.read(self.book)))

    def test_concurrent_review_and_retry_after_lost_response(self):
        p = self.propose()
        stores = [self.store, self.new_store()]
        ready = Barrier(2)

        def approve(uid):
            ready.wait(timeout=30)
            try:
                return stores[uid == 2].decide(*self.context, uid, "approve-1", p["id"], "approve")
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(approve, (2,6)))
        winner, = (r for r in results if r)
        item = winner["item"]
        retry = self.new_store().decide(*self.context, item["checker_id"], "approve-1", p["id"], "approve")
        self.assertTrue(retry["replayed"])
        self.assertEqual(retry["item"], item)
        self.assertEqual(item["proposal_digest"], p["digest"])
        report = self.delivery.read(self.book)
        self.assertEqual(len(report["events"]), 1)
        self.assertEqual(report["summary"]["adjustments"], -450)
        self.assertEqual(self.book.read()["revision"], 0)
        self.assertEqual(self.store.listing(*self.context,5)["items"], [item])

    def test_duplicates_and_stale_revisions(self):
        command = self.command()
        one = self.store.propose(*self.context,1,"key-1", command)
        self.assertTrue(self.store.propose(*self.context,1,"key-1", command)["replayed"])
        with self.assertRaises(Conflict):
            self.store.propose(*self.context,1,"key-1", self.command("limits"))
        limit = self.propose(op="limits")
        other = self.propose()
        self.decide(one["item"])
        with self.assertRaises(Conflict):
            self.decide(other)
        # A settlement version does not affect a limits request.
        self.decide(limit)
        self.assertEqual(self.book.read()["account"]["limits"], LIMITS)
        a, b = self.propose(), self.propose(op="limits")
        self.book.submit("pause", dict(action="halt", enabled=True))
        for stale in (a,b):
            with self.assertRaises(Conflict):
                self.decide(stale)
            self.decide(stale, "cancel", uid=1)
        self.assertTrue(self.book.reconcile()["ok"])

    def test_atomic_rollback_when_recording_final_decision_fails(self):
        for op in ("adjust","limits"):
            p = self.propose(op=op)
            before = self.book.read(), self.delivery.read(self.book)

            def fail_decision(conn, cursor, sql, params, context, executemany):
                if "insert into edge_approval_events" in sql.lower():
                    raise RuntimeError("Injected failure after financial posting")

            event.listen(self.engine,"before_cursor_execute",fail_decision)
            try:
                with self.assertRaisesRegex(RuntimeError,"Injected failure"):
                    self.decide(p, key=op)
            finally:
                event.remove(self.engine,"before_cursor_execute",fail_decision)
            self.assertEqual((self.book.read(), self.delivery.read(self.book)), before)
            self.assertEqual(self.store.listing(*self.context,2)["items"][0]["status"], "PENDING")
            self.assertEqual(self.decide(p, key=op)["item"]["status"], "APPROVED")

    def test_invalid_proposals_and_posttrade_lifecycle(self):
        with self.assertRaises(ValueError):
            self.propose(op="settle", payload={})
        with self.assertRaises(ValueError):
            self.propose(op="adjust", payload=dict(CORRECTION, amount=0))
        self.assertEqual(self.store.listing(*self.context,2)["items"], [])
        self.book.submit("buy", dict(action="order", symbol="INFY", side="BUY", qty=4, kind="MARKET"))
        self.decide(self.propose(op="calendar",payload={"holidays":["2025-02-20"]}))
        p = self.propose(uid=3, op="settle", payload=dict(as_of=MONDAY))
        self.assertEqual(p["preview"]["batch"][0]["qty"], 4)
        self.assertEqual(self.delivery.read(self.book)["summary"]["settled"], 0)
        result = self.decide(p)
        self.assertEqual(result["item"]["receipt"]["batch"],p["preview"]["batch"])
        div = self.propose(op="action",payload=dict(kind="DIVIDEND", symbol="INFY", amount=20))
        self.decide(div)
        self.assertEqual(self.delivery.read(self.book)["summary"]["dividends"], 80)
        self.assertEqual(self.book.read()["revision"],1)

    def test_reviewer_can_close_disabled_makers_request_without_posting(self):
        p = self.propose()
        before = self.book.read(), self.delivery.read(self.book)
        users = self.identity.users
        with transaction(self.engine) as db:
            db.execute(users.update().where(users.c.id == 1).values(enabled=False))
        with self.assertRaises(Denied):
            self.decide(p)
        with self.assertRaises(Denied):
            self.decide(p, "cancel", uid=1)
        item = self.decide(p, "reject", note="Maker access ended")["item"]
        self.assertEqual((item["status"], item["checker"]), ("REJECTED", "staff2"))
        self.assertEqual(before, (self.book.read(), self.delivery.read(self.book)))

    def test_participants_are_rechecked_before_execution(self):
        p = self.propose()
        users = self.identity.users
        for uid, update in ((1,dict(enabled=False)),(1,dict(role="analyst")),(2,dict(enabled=False)),
                            (2,dict(role="trader"))):
            with transaction(self.engine) as db:
                db.execute(users.update().where(users.c.id == uid).values(**update))
            with self.assertRaises(Denied):
                self.decide(p)
            with transaction(self.engine) as db:
                db.execute(users.update().where(users.c.id == uid).values(enabled=True, role="risk"))
        self.assertEqual(self.delivery.read(self.book)["version"], 0)

    def test_drift_after_midnight_rolls_back_and_tampering_blocks_execution(self):
        p = self.propose(op="limits")
        self.book.clock = lambda:FRIDAY + timedelta(days=1)
        with self.assertRaises(Conflict):
            self.decide(p)
        self.assertEqual(self.book.read()["revision"], 0)
        with self.assertRaises(Missing):
            self.store.decide(*self.context, 2, "absent", 999, "approve")
        other = ApprovalStore(self.engine, "public")
        other.start()
        with self.assertRaises(Denied):
            other.listing(*self.context, 2)
        with transaction(self.engine) as db:
            db.execute(self.store.log.update().values(digest="0"*64))
        with self.assertRaises(Conflict):
            self.store.listing(*self.context, 1)
        with self.assertRaises(Conflict):
            self.decide(p)


class ApprovalApiTests(unittest.TestCase):
    def setUp(self):
        from edgedesk.web.paper_api import create_app
        engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "team.db")
        self.addCleanup(engine.dispose)
        self.book = PaperStore(engine, clock=lambda:FRIDAY)
        app = create_app(store=self.book, team=True, run_dashboard=False, run_risk_worker=False,
                         run_experiment_worker=False)
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.credentials = {name:secrets.token_urlsafe(22) for name in ("maker","checker")}
        app.state.identity.bootstrap("maker", self.credentials["maker"])
        self.headers = {"Origin":ORIGIN, "X-Edge-CSRF":self.client.get("/api/v1/auth/session").json()["csrf"]}

    def post(self, url, body, expected=200, key=None):
        headers = self.headers | {"Idempotency-Key":key or uuid4().hex}
        response = self.client.post(url, json=body, headers=headers)
        self.assertEqual(response.status_code, expected, response.text[:160])
        return response.json()

    def login(self, username):
        self.client.cookies.clear()
        self.headers.pop("X-Edge-Session", None)
        session = self.post("/api/v1/auth/login", dict(username=username,password=self.credentials[username]))
        self.headers["X-Edge-Session"] = session["user"]["session_id"]

    def test_login_queue_approve_and_retry_are_scoped_to_verified_session(self):
        self.assertEqual(self.client.get(BASE).status_code, 401)
        self.login("maker")
        self.post("/api/v1/auth/users", dict(username="checker", role="risk",
                  password=self.credentials["checker"]), 201)
        payload = dict(CORRECTION, revision=0, version=0, as_of="2025-02-14")
        self.post("/api/v1/posttrade/adjust", payload, 403)
        self.post("/api/v1/paper/limits", LIMITS, 403)
        body = dict(operation="adjust", payload=payload)
        self.assertEqual(self.client.post(BASE, json=body).status_code, 403)
        self.assertEqual(self.client.post(BASE, json=body, headers=self.headers).status_code, 422)
        self.post(BASE, body | dict(maker_id=1), 422)
        self.post(BASE, body | dict(revision=5), 422)
        self.post(BASE, body | dict(payload=payload | dict(amount=True)), 422)
        self.post(BASE, dict(operation="limits", payload=LIMITS), 422)
        for invalid in (dict(LIMITS, daily_loss=0), dict(LIMITS, max_symbol=True),
                        dict(LIMITS, max_order="55000"), dict(LIMITS, extra=1)):
            self.post(BASE, dict(operation="limits", payload=invalid, revision=0), 422)
        proposal = self.post(BASE, body, key="initial")
        self.assertTrue(self.post(BASE, body, key="initial")["replayed"])
        self.assertEqual(proposal["item"]["maker"], "maker")
        self.assertEqual(self.client.get("/api/v1/posttrade").json()["version"], 0)
        path = BASE + "/" + str(proposal["item"]["id"])
        self.post(path + "/approve", {}, 403)
        self.login("checker")
        self.post(path + "/approve", dict(payload=dict(amount=-999)), 422)
        self.post(path + "/cancel", {}, 403)
        result = self.post(path + "/approve", dict(note="Checked"), key="decision")
        self.assertEqual(result["item"]["receipt"]["cash_delta"], -450)
        retry = self.post(path + "/approve", dict(note="Checked"), key="decision")
        self.assertEqual(retry["item"], result["item"])
        self.assertTrue(retry["replayed"])
        self.post(path + "/approve", dict(note="New note"), 409, key="decision")
        self.post(path + "/reject", dict(note="Already approved"), 409)
        self.assertEqual(self.client.get(BASE).json()["items"], [result["item"]])
        self.assertEqual(self.client.get("/api/v1/posttrade").json()["version"], 1)
        self.assertEqual(self.book.read()["revision"], 0)


if __name__ == "__main__":
    unittest.main()
