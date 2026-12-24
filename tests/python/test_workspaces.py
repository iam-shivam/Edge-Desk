"""Exercise the mounted ASGI apps with the same cookie jar and independent SQL books."""
from datetime import datetime
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

try:
    import argon2
    import jwt
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from sqlalchemy import create_engine
    from sqlalchemy.schema import CreateSchema, DropSchema
    from edgedesk.web.paper_api import create_app, PaperStore, database_engine, IST
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install optional API test dependencies") from exc

HOST = "http://127.0.0.1:8787"
V1 = "/api/v1/"
A = "/w/research/main"
B = "/w/research/trial"


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.schemas = set()
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_home_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    for child in self.schemas:
                        db.execute(DropSchema(child, cascade=True))
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            folder = self.enterContext(TemporaryDirectory())
            self.engine = database_engine(Path(folder) / "team.sqlite3")
        self.addCleanup(self.engine.dispose)
        self.csrf = {}
        self.start()
        self.password = secrets.token_urlsafe(20)
        self.app.state.identity.bootstrap("owner", self.password)
        self.login("", self.password)
        self.other = secrets.token_urlsafe(20)
        self.body = dict(org="research", name="Research desk", username="owner", password=self.other)
        self.provision(None)

    def start(self):
        # Backdated demo books must use the same clock at provisioning and on opening.
        book = PaperStore(self.engine, clock=lambda:datetime(2025, 2, 14, 14, 30, tzinfo=IST))
        self.app = create_app(store=book, run_dashboard=False, team=True,
                              run_risk_worker=False, run_experiment_worker=False, run_outbox_worker=False)
        self.client = TestClient(self.app, base_url=HOST)
        self.client.__enter__()
        self.addCleanup(self.stop, self.client)

    def stop(self, client):
        if not client.is_closed and client is self.client:
            client.__exit__(None, None, None)

    def get(self, prefix, path, **kwargs):
        return self.client.get(prefix + V1 + path, **kwargs)

    def post(self, prefix, path, payload, key=None):
        return self.client.post(prefix + V1 + path, json=payload, headers={
            "X-Edge-CSRF":self.csrf[prefix], "Idempotency-Key":key or uuid4().hex})

    def login(self, prefix, password, user="owner", code=200):
        self.csrf[prefix] = self.get(prefix, "auth/session").json()["csrf"]
        r = self.post(prefix, "auth/login", dict(username=user, password=password))
        self.assertEqual(r.status_code, code, r.text)
        return r.json().get("user")

    def provision(self, account):
        path = "workspaces/accounts" if account else "workspaces/organizations"
        body = dict(self.body, account=account, name="Trial book") if account else self.body
        response = self.post("", path, body)
        self.assertEqual(response.status_code, 201, response.text)
        directory = self.app.state.hub.directory
        slot = directory.lookup("research", account or "main")
        self.assertRegex(slot, "^[a-f0-9]{32}$")
        self.schemas.add("edge_book_" + slot)
        self.assertNotIn(slot, response.text)
        self.assertNotIn(self.other, response.text)

    def test_membership_and_per_account_orders(self):
        self.provision("trial")
        self.assertEqual(self.get(A, "paper").status_code, 401)
        self.assertIn('data-prefix="' + A + '"', self.client.get(A+"/").text)
        self.login(A, self.password, code=401)
        actor = self.login(A, self.other)
        self.assertNotEqual(self.csrf[A], self.csrf[""])
        self.assertEqual(self.get(B, "paper").status_code, 401)
        self.login(B, self.other)
        self.assertEqual(self.get(B, "paper", headers={"X-Edge-Session":actor["session_id"]}).status_code, 401)
        self.assertEqual(self.client.post(A+V1+"paper/halt", json=dict(enabled=True),
                                         headers={"X-Edge-CSRF":self.csrf[""]}).status_code, 403)
        view = self.get(A, "workspaces").json()
        self.assertFalse(view["can_manage"])
        self.assertEqual([o["org"] for o in view["organizations"]], ["research"])
        self.assertEqual([r["account"] for r in view["organizations"][0]["accounts"]], ["main"])
        self.assertEqual(view["history"], [])
        self.assertIn(self.post(A, "workspaces/status", dict(org="research", enabled=False)).status_code, (403,404))
        key = uuid4().hex
        self.assertEqual(self.post(A, "paper/halt", {"enabled":True}, key).status_code, 200)
        self.assertTrue(self.get(A, "paper").json()["account"]["halted"])
        self.assertFalse(self.get(B, "paper").json()["account"]["halted"])
        self.assertEqual(self.post(B, "paper/order", dict(symbol="INFY", side="BUY", qty=1,
                                                           kind="MARKET"), key).status_code, 200)
        self.assertEqual(self.get("", "paper").json()["revision"], 0)
        self.assertEqual(self.get(A, "paper").json()["revision"], 1)
        self.assertEqual(self.get(B, "paper").json()["revision"], 1)
        self.assertIsNot(self.app.state.hub.live[("research","main")].app.state.stream.bus,
                         self.app.state.hub.live[("research","trial")].app.state.stream.bus)
        self.stop(self.client)
        self.start()
        self.login(A, self.other)
        self.assertTrue(self.get(A, "paper").json()["account"]["halted"])
        self.assertEqual(self.get("", "paper").status_code, 401)

    def test_bearer_and_budgets_cannot_cross_books(self):
        self.login(A, self.other)
        r = self.post(A, "keys", dict(label="Analysis", scopes=["paper"]))
        self.assertEqual(r.status_code, 201)
        auth = {"Authorization":"Bearer " + r.json()["token"]}
        self.assertEqual(self.get("", "paper", headers=auth).status_code, 401)
        self.assertEqual(self.get(A, "usage", headers=auth).status_code, 403)
        state = self.get(A, "usage").json()
        self.app.state.hub.live[("research","main")].app.state.quotas.clock = lambda: 101
        limits = dict(state["limits"], credential_rpm=1, account_rpm=2)
        edit = dict(limits=limits, version=state["version"], reason="Exercise account limits")
        self.assertEqual(self.post(A, "usage/limits", edit).status_code, 200)
        result = self.get(A, "paper", headers=auth)
        self.assertEqual(result.status_code, 200)
        self.assertNotIn("csrf", result.json())
        self.assertEqual(result.headers["X-RateLimit-Remaining"], "0")
        limited = self.get(A, "paper", headers=auth)
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.headers["Retry-After"], "19")
        self.assertEqual(limited.json()["scope"], "credential")
        self.assertEqual(self.get(A, "paper").status_code, 200)
        self.assertEqual(self.get(A, "paper").json()["scope"], "account")
        self.assertEqual(self.get(A, "usage").json()["requests"]["account"], 2)
        self.assertEqual(self.get("", "usage").json()["requests"]["account"], 0)
        self.assertEqual(self.get("", "paper").status_code, 200)
        self.assertEqual(self.get(A, "keys").status_code, 200)

    def test_quota_response_rolls_back_and_preserves_duplicate_receipt(self):
        self.login(A, self.other)
        state = self.get(A, "usage").json()
        limits = dict(state["limits"], daily_jobs=1, active_jobs=1)
        edit = dict(limits=limits, version=state["version"], reason="Test daily job budget")
        self.assertEqual(self.post(A, "usage/limits", edit).status_code, 200)
        path = "risk/portfolios"
        basket = dict(name="Private exposure", origin="manual", cash=10000, costs=25,
                      positions=[dict(kind="EQ", symbol="INFY", units=5, entry=102.37, spot=103.25)],
                      shock=dict(spot_pct=-5, iv_pp=3, days=1))
        key = uuid4().hex
        created = self.post(A, path, basket, key)
        self.assertEqual(created.status_code, 202, created.text)
        repeated = self.post(A, path, basket, key)
        self.assertEqual(repeated.json()["job_id"], created.json()["job_id"])
        denied = self.post(A, path, dict(basket, name="Second submission"))
        self.assertEqual(denied.status_code, 429, denied.text)
        self.assertEqual(denied.json()["scope"], "daily")
        self.assertGreater(int(denied.headers["Retry-After"]), 0)
        self.assertEqual(self.get(A, "usage").json()["daily"]["used"], 1)
        self.assertEqual(self.get("", "usage").json()["daily"]["used"], 0)
        self.assertNotIn(basket["name"], self.get("", "risk").text)

    def test_suspend_disconnect_resume_and_unknown_routes(self):
        self.login(A, self.other)
        status = dict(org="research", account="main", enabled=False)
        with self.client.websocket_connect("ws://127.0.0.1:8787"+A+"/ws/v1/stream",
                                           headers={"Origin":HOST}) as ws:
            self.assertIn("session", ws.receive_json())
            self.assertEqual(self.post("", "workspaces/status", status).status_code, 200)
            with self.assertRaises(WebSocketDisconnect) as closed:
                ws.receive_json()
            self.assertEqual(closed.exception.code, 1008)
        self.assertFalse(self.app.state.hub.live)
        for path in (A, "/w/another/main", "/w/home/main", "/w/01/main"):
            self.assertEqual(self.get(path, "paper").status_code, 404)
        self.assertEqual(self.post("", "workspaces/status", dict(status, enabled=True)).status_code, 200)
        self.assertEqual(self.get(A, "paper").status_code, 401)
        self.csrf[A] = self.get(A, "auth/session").json()["csrf"]
        self.assertEqual(self.post(A, "auth/refresh", {}).status_code, 401)
        self.login(A, self.other)
        self.assertEqual(self.post("", "workspaces/status", dict(org="research", enabled=False)).status_code, 200)
        self.assertEqual(self.get(A, "paper").status_code, 404)
        self.assertEqual(self.get("", "paper").status_code, 200)

    def test_home_privileges_and_invalid_names(self):
        self.assertEqual(self.post("", "workspaces/organizations", self.body).status_code, 409)
        self.assertEqual(self.post("", "workspaces/status", dict(org="home", enabled=False)).status_code, 409)
        self.assertEqual(self.post("", "workspaces/accounts", dict(self.body, account="../main")).status_code, 422)
        self.assertEqual(self.post("", "auth/users", dict(username="audit", role="auditor",
                                                          password=self.password)).status_code, 201)
        self.login("", self.password, "audit")
        self.assertEqual(self.post("", "workspaces/status", dict(org="research", enabled=False)).status_code, 403)
        self.assertNotIn("research", self.get("", "workspaces").text)
        self.assertEqual(self.get(A, "paper").status_code, 401)
