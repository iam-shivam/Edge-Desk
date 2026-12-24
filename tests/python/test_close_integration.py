"""Restart, browser, scheduler and isolation boundaries. No market access."""
from datetime import datetime, timedelta
import os
import secrets
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    import argon2
    import jwt
    from fastapi.testclient import TestClient
    from sqlalchemy.schema import DropSchema
    from edgedesk.web.paper_api import create_app, PaperStore
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install optional API test dependencies") from exc

from edgedesk.settlement import daily_worker
from edgedesk.market.research import IST
from tests.python.test_operations_api import database

HOST = "http://127.0.0.1:8787"
API = "/api/v1/"
LIVE = "/w/lab/main"
PAUSED = "/w/lab/paused"
ORDER = dict(kind="MARKET", side="BUY", qty=1, symbol="INFY")


class OvernightTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"EDGE_EOD_AUDIT":"0"}))
        self.now = datetime(2025, 2, 14, 14, 30, tzinfo=IST)
        self.engine = database(self, os.getenv("EDGE_TEST_PG") == "1")
        self.password = secrets.token_urlsafe(22)
        self.csrf = {}

    def host(self, *, team=True, run=False):
        self.book = PaperStore(self.engine, clock=lambda:self.now)
        self.app = create_app(store=self.book, team=team, run_dashboard=False,
                              run_risk_worker=False, run_experiment_worker=False,
                              run_outbox_worker=False, run_close_worker=run)
        return TestClient(self.app, base_url=HOST)

    def get(self, prefix, path="daily-close"):
        r = self.client.get(prefix + API + path)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, prefix, path, body, status=200, key=None):
        r = self.client.post(prefix + API + path, json=body, headers={
            "Idempotency-Key":key or uuid4().hex, "X-Edge-CSRF":self.csrf[prefix]})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def login(self, prefix, user="owner"):
        self.csrf[prefix] = self.get(prefix, "auth/session")["csrf"]
        self.post(prefix, "auth/login", dict(username=user,password=self.password))

    def enroll(self, account=None):
        org = dict(name="Research lab", org="lab", username="owner", password=self.password)
        if account:
            self.post("", "workspaces/accounts", dict(org, account=account), 201)
        else:
            self.post("", "workspaces/organizations", org, 201)
        if self.engine.dialect.name == "postgresql":
            slot = self.app.state.hub.directory.lookup("lab", account or "main")
            self.assertRegex(slot, "^[0-9a-f]{32}$")

            def cleanup():
                with self.engine.begin() as db:
                    db.execute(DropSchema("edge_book_"+slot, cascade=True))
            self.addCleanup(cleanup)

    def enable(self, prefix):
        self.post(prefix, "paper/order", ORDER)
        config = dict(enabled=True, version=0, reason="Daily review of eligible trades")
        return self.post(prefix, "daily-close/policy", config)

    def test_restart_without_browser_processes_each_enabled_book_once(self):
        with self.host() as self.client:
            self.app.state.identity.bootstrap("owner", self.password)
            self.login("")
            self.enroll()
            self.enroll("paused")
            for prefix in ("", LIVE, PAUSED):
                if prefix:
                    self.login(prefix)
                self.assertTrue(self.enable(prefix)["enabled"])
            self.post("", "workspaces/status", dict(org="lab",account="paused",enabled=False))
        self.now = self.now.replace(hour=16,minute=5)
        # The one-pass job makes no HTTP requests and opens no dashboard sessions.
        result = daily_worker.run(PaperStore(self.engine, clock=lambda:self.now), "default")
        self.assertEqual(result["status"], {"completed":2,"suspended":1})
        with self.host(run=True) as self.client:
            supervisor = self.app.state.close_supervisor
            self.client.portal.call(supervisor.scan)
            self.assertFalse(self.app.state.hub.live)
            self.login("")
            state = self.get("")
            self.assertTrue(state["supervisor"]["running"])
            statuses = {s["org"]+"/"+s["account"]:s["status"] for s in state["accounts"]}
            self.assertEqual(statuses, {"home/main":"completed","lab/main":"completed","lab/paused":"suspended"})
            for row in state["accounts"]:
                self.assertEqual(set(row), {"org","account","enabled","date","status","checked_at"})
            self.login(LIVE)
            self.assertEqual(self.get(LIVE)["accounts"], [])
            for prefix in ("", LIVE):
                events = self.get(prefix, "posttrade")["events"]
                self.assertEqual(len(events), 1)
                self.assertTrue(events[0]["scheduled"])
                self.assertEqual(self.get(prefix, "paper")["revision"], 1)
            self.assertEqual(self.client.get(PAUSED+API+"daily-close").status_code, 404)
            self.assertEqual(self.get(LIVE, "cases")["items"], [])

    def test_unknown_storage_isolated_and_session_only_controls(self):
        with self.host() as self.client:
            self.app.state.identity.bootstrap("owner", self.password)
            self.login("")
            self.enroll()
            self.enable("")
            self.now += timedelta(hours=2)
            supervisor = self.app.state.close_supervisor
            with patch.object(supervisor.directory, "open_book", side_effect=LookupError("private path")):
                self.client.portal.call(supervisor.scan)
            overview = self.get("")
            self.assertNotIn("private path", str(overview))
            self.assertEqual({s["status"] for s in overview["accounts"]}, {"completed","unavailable"})
            self.assertEqual(self.get("", "posttrade")["version"], 1)
            key = self.post("", "keys", dict(label="Observer", scopes=["paper","operations"]), 201)["token"]
            for path in ("cases", "daily-close"):
                r = self.client.get(API+path, headers={"Authorization":"Bearer "+key})
                self.assertEqual(r.status_code, 403)
            self.post("", "auth/users", dict(username="observer", role="auditor",password=self.password), 201)
            self.login("", "observer")
            self.assertFalse(self.get("")["can_manage"])
            self.assertFalse(self.get("")["accounts"])
            self.post("", "daily-close/policy", dict(version=1, enabled=False,reason="No permission"), 403)
            self.post("", "daily-close/retry", {}, 403)
            self.post("", "cases/import", {}, 403)


class PersonalTests(unittest.TestCase):
    def test_personal_policy_preconditions_and_rollback(self):
        engine = database(self, False)
        with patch.dict(os.environ, {"EDGE_EOD_AUDIT":"0"}):
            book = PaperStore(engine)
            app = create_app(store=book, run_dashboard=False, run_close_worker=False,
                             run_outbox_worker=False, run_risk_worker=False, run_experiment_worker=False)
            with TestClient(app, base_url=HOST) as client:
                path = API+"daily-close"
                initial = client.get(path).json()
                self.assertTrue(initial["can_manage"])
                self.assertFalse(initial["accounts"])
                body = dict(version=0,enabled=True,reason="Run my daily audit")
                headers = {"Idempotency-Key":uuid4().hex}
                self.assertEqual(client.post(path+"/policy",json=body,headers=headers).status_code,403)
                headers["X-Edge-CSRF"] = initial["csrf"]
                for _ in range(2):
                    self.assertEqual(client.post(path+"/policy",json=body,headers=headers).status_code,200)
                headers["Idempotency-Key"] = uuid4().hex
                self.assertEqual(client.post(path+"/policy",json=body,headers=headers).status_code,409)
                self.assertEqual(len(client.get(path).json()["history"]),1)
                self.assertEqual(client.get(API+"cases").status_code,404)
                self.assertTrue(client.get(API+"posttrade").json()["eod_enabled"])
                self.assertEqual(book.read()["revision"],0)
