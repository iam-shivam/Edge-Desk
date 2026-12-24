"""Reconciliation isolation, conflicting operators and independent decisions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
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
    from sqlalchemy import create_engine, event, select
    from sqlalchemy.schema import CreateSchema, DropSchema
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install the optional API test dependencies") from exc

from edgedesk.settlement.approval_store import ApprovalStore
from edgedesk.settlement.case_api import BASE
from edgedesk.settlement.case_store import CaseStore
from edgedesk.accounts.identity_store import IdentityStore, Forbidden
from edgedesk.trading.paper_store import PaperStore, database_engine, transaction, Conflict
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.market.research import IST

FRIDAY = datetime(2025, 2, 14, 14, 30, tzinfo=IST)
MISMATCH = "symbol,qty,amount_inr\nCASH,0,99500.00\n"


def statement(view, text):
    return dict(version=view["version"], revision=view["revision"], as_of=view["as_of"], csv_text=text)


class CaseFixture:
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_cases_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            self.engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "team.db")
        self.addCleanup(self.engine.dispose)
        self.now = FRIDAY
        self.store, self.users = self.open("demo")
        self.admin, self.risk, self.trader, self.audit, self.analyst = self.users
        self.original = self.store.book.read()
        self.start = self.store.listing(self.admin)

    def open(self, account):
        book = PaperStore(self.engine, account, clock=lambda:self.now)
        book.start()
        identity = IdentityStore(self.engine, account, secrets.token_bytes(48))
        identity.start()
        approvals, settlement = ApprovalStore(self.engine, account), PostTradeStore(self.engine, account)
        approvals.start()
        settlement.start()
        store = CaseStore(book, settlement, identity, approvals)
        store.start()
        actors = []
        with identity._write() as db:
            for i, role in enumerate(("admin","risk","trader","auditor","analyst"), 1):
                result = db.execute(identity.users.insert().values(account=account, username=f"staff{i}",
                    role=role, enabled=True, created=1, password_hash="unused"))
                member = identity._user(db, result.inserted_primary_key[0])
                actors.append(identity._issue(db, member)["user"])
        return store, actors

    def create(self, text=MISMATCH):
        return self.store.command(self.admin, uuid4().hex, "import", None, statement(self.start, text))["item"]

    def change(self, case, action, actor=None, **extra):
        body = dict(case_version=case["version"], note="Reviewed evidence", **extra)
        return self.store.command(actor or self.admin, uuid4().hex, action, case["id"], body)["item"]

    def pending(self):
        item = self.change(self.create(), "assign", owner="staff1")
        return self.change(item, "submit", **statement(self.start, self.start["statement_template"]))


class CaseStoreTests(CaseFixture, unittest.TestCase):
    def test_duplicate_normalization_holdings_age_and_private_receipts(self):
        text = MISMATCH + "INFY,4,12.34\n"
        first = self.create(text)
        other = self.create("symbol,qty,amount_inr\ninfy,4,12.34\nCASH,0,99500\n")
        self.assertEqual(first["id"], other["id"])
        self.assertEqual(other["version"], 1)
        self.assertEqual(len(other["history"]), 1)
        self.assertEqual([d["delta_paise"] for d in other["differences"]], [-50000, 1234])
        self.assertEqual(other["differences"][1]["delta_qty"], 4)
        self.assertEqual(other["severity"], "high")
        self.assertIsNone(self.create(self.start["statement_template"]))
        self.now += timedelta(hours=25)
        reopened = CaseStore(self.store.book, self.store.settlement, self.store.identity, self.store.approvals)
        reopened.start()
        item = reopened.listing(self.audit)["items"][0]
        self.assertEqual(item["age_hours"], 25)
        self.assertTrue(item["escalated"])
        self.assertEqual(item["actions"], [])
        with self.engine.connect() as db:
            for table in (self.store.cases, self.store.receipts):
                contents = json.dumps([dict(r) for r in db.execute(select(table)).mappings()])
                self.assertNotIn("amount_inr", contents)
                self.assertNotIn("csv_text", contents)
        self.now = FRIDAY  # Compare the same valuation day after the ageing check.
        self.assertEqual(self.store.book.read(), self.original)

    def test_no_stale_or_self_approval_and_no_financial_side_effect(self):
        case = self.change(self.create(), "assign", owner="staff3")
        with self.assertRaises(PermissionError):
            self.change(case, "submit", **statement(self.start, MISMATCH))
        with self.assertRaises(Conflict):
            self.change(case, "submit", self.trader, **statement(self.start, MISMATCH))
        case = self.change(case, "submit", self.trader, **statement(self.start, self.start["statement_template"]))
        for user in (self.admin, self.trader):
            with self.assertRaises(PermissionError):
                self.change(case, "review", user, decision="approve")
        self.store.book.submit("halt", dict(action="halt", enabled=True))
        self.assertTrue(self.store.listing(self.risk)["items"][0]["stale"])
        with self.assertRaises(Conflict):
            self.change(case, "review", self.risk, decision="approve")
        case = self.change(case, "review", self.risk, decision="return")
        current = self.store.listing(self.trader)
        case = self.change(case, "submit", self.trader, **statement(current, current["statement_template"]))
        self.store.settlement.submit(self.store.book, "check", "audit",
            {k:current[k] for k in ("as_of","revision","version")})
        with self.assertRaises(Conflict):
            self.change(case, "review", self.risk, decision="approve")
        self.assertEqual(self.store.book.read()["revision"], 1)
        self.assertEqual(self.store.listing(self.admin)["version"], 1)

    def test_approval_reference_and_review_do_not_post_twice(self):
        case = self.change(self.create(), "assign", owner="staff1")
        with self.assertRaises(ValueError):
            self.change(case, "submit", approval_id=7, **statement(self.start, self.start["statement_template"]))
        args = self.store.book, self.store.settlement, self.store.identity
        command = dict(operation="adjust", revision=0, version=0,
            payload=dict(as_of=self.start["as_of"], revision=0, version=0, amount=-50000, reason="Match cash"))
        proposal = self.store.approvals.propose(*args, self.admin["id"], "proposal", command)["item"]
        self.store.approvals.decide(*args, self.risk["id"], "decision", proposal["id"], "approve")
        current = self.store.listing(self.admin)
        item = self.change(case, "submit", approval_id=proposal["id"], **statement(current, MISMATCH))
        self.assertEqual(item["approval_id"], proposal["id"])
        result = self.change(item, "review", self.risk, decision="approve")
        self.assertEqual(result["state"], "resolved")
        self.assertEqual(result["history"][-1]["actor"], "staff2")
        self.assertEqual(self.change(result, "reopen", self.risk)["state"], "investigating")
        self.assertEqual(self.store.listing(self.admin)["version"], 1)
        self.assertEqual(self.store.book.read(), self.original)

    def test_account_and_role_boundaries(self):
        other, users = self.open("public")
        item = self.create()
        self.assertEqual(other.listing(users[0])["items"], [])
        with self.assertRaises(LookupError):
            other.command(users[0], "change", "note", item["id"], dict(case_version=1, note="A valid note"))
        with self.assertRaises(ValueError):
            CaseStore(self.store.book, other.settlement, self.store.identity, self.store.approvals)
        with self.assertRaises(Forbidden):
            self.store.listing(self.analyst)
        with self.assertRaises(Forbidden):
            self.change(item, "note", self.audit)
        with self.assertRaises(PermissionError):
            self.change(item, "assign", self.trader, owner="staff2")
        with self.assertRaises(ValueError):
            self.change(item, "assign", owner="staff4")
        self.assertEqual(self.change(item, "assign", self.trader, owner="staff3")["owner"], "staff3")

    def test_atomic_conflicting_reviews_and_idempotent_replay(self):
        case = self.pending()
        gate = Barrier(2)

        def decide(key):
            gate.wait(timeout=30)
            try:
                body = dict(case_version=case["version"], note="Decision made", decision="approve")
                self.store.command(self.risk, key, "review", case["id"], body)
                return key
            except Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(decide, ("accept1", "accept2")))
        self.assertEqual(outcomes.count(None), 1)
        key = next(k for k in outcomes if k)
        body = dict(case_version=case["version"], note="Decision made", decision="approve")
        replay = self.store.command(self.risk, key, "review", case["id"], body)
        self.assertTrue(replay["replayed"])
        self.assertEqual(len(replay["item"]["history"]), 4)
        with self.assertRaises(Conflict):
            self.store.command(self.risk, key, "review", case["id"], dict(body, decision="return"))

    def test_rollback_on_missing_history_receipt(self):
        def fail(connection, cursor, sql, *args):
            if "INSERT INTO edge_recon_receipts" in sql:
                raise RuntimeError("Simulated history failure")

        event.listen(self.engine, "before_cursor_execute", fail)
        try:
            with self.assertRaises(RuntimeError):
                self.create()
        finally:
            event.remove(self.engine, "before_cursor_execute", fail)
        self.assertEqual(self.store.listing(self.admin)["items"], [])
        self.assertEqual(self.create()["version"], 1)


class CaseApiTests(unittest.TestCase):
    def test_case_inbox_requires_team_session_and_versioned_posts(self):
        from edgedesk.web.paper_api import create_app
        folder = self.enterContext(TemporaryDirectory())
        book = PaperStore(database_engine(Path(folder)/"team.db"), clock=lambda:FRIDAY)
        app = create_app(store=book, team=True, run_dashboard=False, run_outbox_worker=False,
                         run_risk_worker=False, run_experiment_worker=False)
        client = self.enterContext(TestClient(app, base_url="http://127.0.0.1:8787"))
        self.assertEqual(client.get(BASE).status_code, 401)
        password = secrets.token_urlsafe(24)
        app.state.identity.bootstrap("owner", password)
        csrf = client.get("/api/v1/auth/session").json()["csrf"]

        def post(path, body):
            return client.post(path, json=body, headers={"X-Edge-CSRF":csrf, "Idempotency-Key":uuid4().hex})

        self.assertEqual(post("/api/v1/auth/login", dict(username="owner",password=password)).status_code, 200)
        view = client.get(BASE).json()
        self.assertEqual(view["csrf"], csrf)
        payload = statement(view, MISMATCH)
        self.assertEqual(client.post(BASE+"/import", json=payload).status_code, 403)
        invalid = post(BASE+"/import", dict(payload, csv_text="confidential raw input"))
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("confidential", invalid.text)
        result = post(BASE+"/import", payload)
        self.assertEqual(result.status_code, 200, result.text)
        item = result.json()["item"]
        path = f"{BASE}/{item['id']}/assign"
        body = dict(case_version=1, owner="owner", note="Reviewing cash")
        self.assertEqual(post(path, body).status_code, 200)
        self.assertEqual(post(path, body).status_code, 409)
        self.assertEqual(book.read()["revision"], 0)
