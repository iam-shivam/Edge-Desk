"""Credential lifecycle, session boundaries and SQL concurrency in disposable stores."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    import alembic
    import argon2
    import jwt
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, select
    from sqlalchemy.schema import CreateSchema, DropSchema
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install team dependencies for the API key tests") from exc

from edgedesk.accounts.api_keys import APIKeys, MAX_KEYS, permitted
from edgedesk.accounts.identity_store import IdentityStore, Forbidden
from edgedesk.accounts.key_api import BASE
from edgedesk.trading.paper_store import PaperStore, Conflict, database_engine, transaction


class KeyStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_keys_" + uuid4().hex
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
            self.engine = database_engine(Path(directory) / "keys.db")
        self.addCleanup(self.engine.dispose)
        self.paper = PaperStore(self.engine)
        self.paper.start()
        self.before = self.paper.read()
        self.clock = 1_700_000_000
        self.password = secrets.token_urlsafe(24)
        self.users, self.keys = self.open("demo")
        self.users.bootstrap("owner", self.password)
        self.admin = self.users.login("owner", self.password)["user"]

    def open(self, source):
        users = IdentityStore(self.engine, source, secrets.token_bytes(32), clock=lambda:self.clock)
        users.start()
        keys = APIKeys(self.engine, source, users)
        keys.start()
        return users, keys

    def tearDown(self):
        self.assertEqual(self.paper.read(), self.before)

    def test_scopes_and_owner_permissions(self):
        self.users.create(self.admin, "researcher", self.password, "analyst")
        analyst = self.users.login("researcher", self.password)["user"]
        self.assertEqual(set(self.keys.listing(analyst)["available"]), {"research", "market"})
        with self.assertRaises(Forbidden):
            self.keys.create(analyst, "Desk", ["paper"])
        grant = self.keys.create(analyst, "Desk", ["research"])
        key_id = grant["key"]["id"]
        user = self.keys.authenticate(grant["token"])
        for path in ("/api/v1/replay", "/api/v1/experiments", "/api/v1/experiments/10/audit"):
            self.assertTrue(permitted(user, "GET", path))
            self.assertFalse(permitted(user, "POST", path))
        for path in (BASE, "/api/state", "/api/v1/approvals", "/api/v1/auth/session",
                     "/api/v1/experiments/12/retry", "/api/v1/ops/events"):
            self.assertFalse(permitted(user, "GET", path))
        # A wider credential can never grant what the current role denies.
        self.assertFalse(permitted(dict(user, scopes=["risk"]), "GET", "/api/v1/risk"))
        with self.assertRaises(Forbidden):
            self.keys.listing(user)
        with self.assertRaises(Forbidden):
            self.keys.rotate(self.admin, key_id)
        self.keys.create(self.admin, "Private", ["operations"])
        self.assertEqual(len(self.keys.listing(analyst)["keys"]), 1)
        self.assertEqual(len(self.keys.listing(self.admin)["keys"]), 2)
        other_id = self.keys.listing(self.admin)["keys"][0]["id"]
        with self.assertRaises(LookupError):
            self.keys.revoke(analyst, other_id)
        self.keys.revoke(self.admin, key_id)
        self.assertIsNone(self.keys.authenticate(grant["token"]))
        self.assertEqual(self.keys.listing(analyst)["history"][0]["event"], "key_revoked")

    def test_one_time_secret_source_and_exact_expiry(self):
        response = self.keys.create(self.admin, "Metrics", ["operations"], 1)
        token = response["token"]
        self.assertRegex(token, r"^edk_[A-Za-z0-9_-]{43}$")
        self.assertIsNone(response["key"]["last_used"])
        self.assertTrue(response["key"]["hint"].endswith(token[-4:]))
        owner = self.keys.authenticate(token)
        self.assertTrue(permitted(owner, "GET", "/api/v1/ops/metrics"))
        self.assertEqual(owner["username"], self.admin["username"])
        self.assertIsNotNone(self.keys.listing(self.admin)["keys"][0]["last_used"])
        with transaction(self.engine, False) as db:
            for table in (self.keys.keys, self.users.history):
                self.assertNotIn(token, str(db.execute(select(table)).all()))
        self.assertNotIn(token, json.dumps(self.keys.listing(self.admin)))
        with self.assertRaises(ValueError):
            self.keys.create(self.admin, token, ["market"])
        PaperStore(self.engine, "public").start()
        _, other = self.open("public")
        self.assertIsNone(other.authenticate(token))
        with self.assertRaises(ValueError):
            APIKeys(self.engine, "public", self.users)
        self.users.logout(self.admin, "")
        _, restarted = self.open("demo")
        self.clock += 86400-1
        self.assertEqual(restarted.authenticate(token), owner)
        self.clock += 1
        self.assertIsNone(restarted.authenticate(token))

    def test_concurrent_rotation_rollback_and_limit(self):
        created = [self.keys.create(self.admin, "Batch", ["market"]) for _ in range(MAX_KEYS)]
        with self.assertRaises(Conflict):
            self.keys.create(self.admin, "Extra", ["market"])
        token, key_id = created[0]["token"], created[0]["key"]["id"]
        with patch.object(self.users, "_audit", side_effect=RuntimeError("rollback")):
            with self.assertRaises(RuntimeError):
                self.keys.rotate(self.admin, key_id)
        self.assertIsNotNone(self.keys.authenticate(token))
        barrier = Barrier(2)

        def rotate(_):
            barrier.wait(timeout=30)
            try:
                return self.keys.rotate(self.admin, key_id)
            except Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            results = [row for row in pool.map(rotate, range(2)) if row]
        self.assertEqual(len(results), 1)
        self.assertIsNone(self.keys.authenticate(token))
        self.assertIsNotNone(self.keys.authenticate(results[0]["token"]))
        items = self.keys.listing(self.admin)
        self.assertEqual(sum(row["status"] == "active" for row in items["keys"]), MAX_KEYS)
        self.assertEqual(sum(row["event"] == "key_rotated" for row in items["history"]), 1)

    def test_disable_role_change_and_password_change_are_permanent(self):
        account = self.users.create(self.admin, "desk", self.password, "trader")
        tokens = []
        for change, restore in ((dict(enabled=False), dict(enabled=True)),
                                (dict(role="analyst"), dict(role="trader"))):
            owner = self.users.login("desk", self.password)["user"]
            token = self.keys.create(owner, "Daily", ["paper"])["token"]
            tokens.append(token)
            self.users.update(self.admin, account["id"], **change)
            self.assertIsNone(self.keys.authenticate(token))
            self.users.update(self.admin, account["id"], **restore)
            self.assertIsNone(self.keys.authenticate(token))
        owner = self.users.login("desk", self.password)["user"]
        tokens.append(self.keys.create(owner, "Daily", ["market"])["token"])
        self.users.password(owner, self.password, secrets.token_urlsafe(24))
        self.assertTrue(all(self.keys.authenticate(token) is None for token in tokens))
        metadata = self.keys.listing(self.admin)
        self.assertTrue(all(key["status"] == "revoked" for key in metadata["keys"]))
        self.assertEqual(sum(row["event"] == "keys_revoked" for row in metadata["history"]), 3)


class KeyApiTests(unittest.TestCase):
    def setUp(self):
        from edgedesk.web.paper_api import create_app
        root = self.enterContext(TemporaryDirectory())
        engine = database_engine(Path(root) / "team.db")
        self.addCleanup(engine.dispose)
        self.book = PaperStore(engine)
        app = create_app(store=self.book, run_dashboard=False, team=True, run_outbox_worker=False,
                         run_risk_worker=False, run_experiment_worker=False)
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1:8787"))
        self.before = self.book.read()
        password = secrets.token_urlsafe(24)
        app.state.identity.bootstrap("owner", password)
        self.headers = {"X-Edge-CSRF":self.client.get("/api/v1/auth/session").json()["csrf"]}
        login = self.client.post("/api/v1/auth/login", json=dict(username="owner",password=password),
                                 headers=self.headers)
        self.assertEqual(login.status_code, 200)

    def tearDown(self):
        self.assertEqual(self.book.read(), self.before)

    def issue(self):
        result = self.client.post(BASE, json={"label":"Read market data", "scopes":["market"]},
                                  headers=self.headers)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.headers.get("cache-control"), "no-store")
        return result.json()

    def test_session_guards_and_rotation(self):
        self.assertEqual(self.client.post(BASE, json={}).status_code, 403)
        for bad in ({"scopes":[]}, {"scopes":["market", "market"]}, {"scopes":["admin"]},
                    {"expires_days":31}, {"expires_days":True}, {"label":" "}, {"owner_id":2}):
            req = {"label":"Data", "scopes":["market"]} | bad
            self.assertEqual(self.client.post(BASE, json=req, headers=self.headers).status_code, 422)
        grant = self.issue()
        key_id = grant["key"]["id"]
        response = self.client.post(f"{BASE}/{key_id}/rotate", json={}, headers=self.headers)
        self.assertEqual(response.status_code, 201)
        replacement = response.json()
        self.assertNotEqual(grant["token"], replacement["token"])
        revoked = self.client.post(BASE + "/" + str(replacement["key"]["id"]) + "/revoke",
                                   json={}, headers=self.headers)
        self.assertEqual(revoked.json()["key"]["status"], "revoked")
        for path in (BASE, "/api/v1/auth/history"):
            view = self.client.get(path)
            self.assertEqual(view.status_code, 200)
            for token in (grant["token"], replacement["token"]):
                self.assertNotIn(token, view.text)

    def test_prometheus_key_is_limited_to_metrics(self):
        result = self.client.post(BASE, json={"label":"Local scraper","scopes":["metrics"]},
                                  headers=self.headers)
        self.assertEqual(result.status_code, 201)
        auth = {"Authorization":"Bearer "+result.json()["token"]}
        self.client.cookies.clear()
        allowed = self.client.get("/api/v1/ops/metrics", headers=auth)
        self.assertEqual(allowed.status_code, 200)
        self.assertIn("edge_backup_verified", allowed.text)
        for path in ("/api/v1/ops/overview","/api/v1/ops/events","/api/v1/paper"):
            self.assertEqual(self.client.get(path, headers=auth).status_code, 403)
        self.assertEqual(self.client.get("/api/v1/ops/metrics").status_code, 401)

    def test_bearer_cannot_inherit_admin_cookie_or_modify_data(self):
        grant = self.issue()
        auth = {"Authorization":"Bearer " + grant["token"]}
        # An explicit machine credential cannot fall back to a more powerful browser session.
        self.assertEqual(self.client.get(BASE, headers=auth).status_code, 403)
        self.assertEqual(self.client.get("/api/v1/paper", headers=auth).status_code, 403)
        self.assertEqual(self.client.post(BASE, headers=self.headers | auth, json={}).status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/state", headers=auth).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/approvals", headers=auth).status_code, 403)
        self.assertEqual(self.client.post("/api/v1/paper/halt", headers=auth,
                                          json={"enabled":True}).status_code, 403)
        self.assertEqual(self.client.get("/api/state").status_code, 401)


if __name__ == "__main__":
    unittest.main()
