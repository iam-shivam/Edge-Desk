"""Disposable local team users, rotation, account boundaries and race tests."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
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
    raise unittest.SkipTest("Install the team dependencies for identity tests") from exc

from edgedesk.accounts.identity_store import (IdentityStore, Cooldown, Denied, Forbidden, provisioned, FAILURES,
                            ACCESS_SECONDS, SESSION_SECONDS, COOLDOWN)
from edgedesk.accounts.identity_api import ACCESS, REFRESH, BASE
from edgedesk.trading.paper_store import PaperStore, Conflict, database_engine, transaction


class IdentityStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_identity_" + uuid4().hex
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
            self.engine = database_engine(Path(directory) / "identity.db")
        self.addCleanup(self.engine.dispose)
        self.paper = PaperStore(self.engine)
        self.paper.start()
        self.before = self.paper.read()
        self.clock, self.secret = 1_700_000_000, secrets.token_bytes(32)
        self.password = secrets.token_urlsafe(24)
        self.store = self.open_store()

    def open_store(self, source="demo", secret=None):
        store = IdentityStore(self.engine, source, secret or self.secret, clock=lambda:self.clock)
        store.start()
        return store

    def sign_in(self):
        self.store.bootstrap("owner", self.password)
        return self.store.login("owner", self.password)

    def tearDown(self):
        self.assertEqual(self.paper.read(), self.before)

    def test_bootstrap_race_and_source_boundary(self):
        self.assertFalse(provisioned(self.engine))
        with self.assertRaises(ValueError):
            IdentityStore(self.engine, "demo", secrets.token_bytes(16))
        with self.assertRaises(ValueError):
            self.store.bootstrap("owner", "short")
        ready = Barrier(2)
        peers = [self.store, self.open_store()]

        def register(i):
            ready.wait(timeout=30)
            try:
                return peers[i].bootstrap(f"staff{i}", self.password)
            except Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = [result for result in pool.map(register, range(2)) if result]
        self.assertEqual(len(winners), 1)
        self.assertTrue(provisioned(self.engine))
        self.assertTrue(provisioned(self.engine, "demo"))
        self.assertFalse(provisioned(self.engine, "public"))
        name = winners[0]["username"]
        grant = self.store.login(name, self.password)
        principal = self.store.authenticate(grant["access"])
        self.assertEqual(principal["role"], "admin")
        PaperStore(self.engine, "public").start()
        other = self.open_store("public")
        other.bootstrap(name, secrets.token_urlsafe(24))
        self.assertIsNone(other.authenticate(grant["access"]))
        with self.assertRaises(Denied):
            other.refresh(grant["refresh"])
        with transaction(self.engine) as db:
            self.assertIsNone(other.actor(db, principal["id"]))
        with self.assertRaises(Conflict):
            self.store.update(principal, principal["id"], enabled=False)

    def test_expiry_rotation_replay_and_revocation(self):
        grant = self.sign_in()
        self.assertIsNone(self.store.authenticate(None))
        self.assertIsNone(self.store.authenticate("invalid"))
        changed = grant["access"][:-6] + "!"
        self.assertIsNone(self.store.authenticate(changed))
        self.clock += ACCESS_SECONDS
        self.assertIsNone(self.store.authenticate(grant["access"]))
        peers = [self.store, self.open_store()]
        barrier = Barrier(2)

        def rotate(i):
            barrier.wait(timeout=30)
            try:
                return peers[i].refresh(grant["refresh"])
            except Denied:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = [result for result in pool.map(rotate, range(2)) if result]
        self.assertEqual(len(winners), 1)
        new = winners[0]
        self.assertEqual(new["user"], grant["user"])
        self.assertEqual(new["refresh_age"], SESSION_SECONDS-ACCESS_SECONDS)
        self.assertEqual(self.store.authenticate(new["access"]), new["user"])
        restarted = self.open_store(secret=secrets.token_bytes(32))
        self.assertIsNone(restarted.authenticate(new["access"]))
        with self.assertRaises(Denied):
            restarted.refresh(new["refresh"])
        latest = self.store.refresh(new["refresh"])
        self.assertIsNone(self.store.authenticate(new["access"]))
        self.clock += SESSION_SECONDS-ACCESS_SECONDS-5
        final = self.store.refresh(latest["refresh"])
        self.assertEqual(final["access_age"], 5)
        self.clock += 5
        with self.assertRaises(Denied):
            self.store.refresh(final["refresh"])
        self.assertIsNone(self.store.authenticate(final["access"]))

    def test_failed_attempts_and_private_history(self):
        grant = self.sign_in()
        bad = secrets.token_urlsafe(16)
        for _ in range(FAILURES-1):
            with self.assertRaises(Denied):
                self.store.login("owner", bad)
        with self.assertRaises(Cooldown):
            self.store.login("owner", bad)
        reloaded = self.open_store()
        with self.assertRaises(Cooldown):
            reloaded.login("owner", self.password)
        self.clock += COOLDOWN
        reloaded.login("owner", self.password)
        with transaction(self.engine, False) as db:
            hashed = db.scalar(select(self.store.users.c.password_hash))
            self.assertTrue(hashed.startswith("$argon2id$"))
            self.assertNotIn(grant["refresh"], str(db.execute(select(self.store.sessions)).all()))
        history = str(self.store.list_history(grant["user"]))
        self.assertIn("cooldown", history)
        for value in (bad, self.password, grant["access"], grant["refresh"], grant["user"]["session_id"], hashed):
            self.assertNotIn(value, history)

    def test_role_changes_password_and_user_disable_revoke_all_sessions(self):
        owner = self.sign_in()["user"]
        reader = self.store.create(owner, "reader", self.password, "analyst")
        first, second = [self.store.login("reader", self.password) for _ in range(2)]
        with self.assertRaises(Forbidden):
            self.store.update(first["user"], owner["id"], enabled=False)
        with self.assertRaises(LookupError):
            self.store.revoke(first["user"], owner["session_id"])
        new = secrets.token_urlsafe(24)
        self.store.password(first["user"], self.password, new)
        for grant in (first, second):
            self.assertIsNone(self.store.authenticate(grant["access"]))
            with self.assertRaises(Denied):
                self.store.refresh(grant["refresh"])
        third = self.store.login("reader", new)
        self.store.update(owner, reader["id"], role="auditor")
        self.assertIsNone(self.store.authenticate(third["access"]))
        current = self.store.login("reader", new)["user"]
        self.assertEqual(current["role"], "auditor")
        self.assertEqual(len(self.store.list_sessions(current)), 1)
        self.assertTrue(self.store.list_history(current))
        self.store.update(owner, reader["id"], enabled=False)
        with transaction(self.engine) as db:
            self.assertIsNone(self.store.actor(db, reader["id"]))
        with self.assertRaises(Denied):
            self.store.login("reader", new)
        self.store.update(owner, reader["id"], enabled=True)
        with self.assertRaises(Denied):
            self.store.list_sessions(current)


class IdentityApiTests(unittest.TestCase):
    def setUp(self):
        from edgedesk.web.paper_api import create_app
        root = self.enterContext(TemporaryDirectory())
        engine = database_engine(Path(root) / "team.db")
        self.addCleanup(engine.dispose)
        self.book = PaperStore(engine)
        app = create_app(store=self.book, run_dashboard=False, team=True,
                         run_risk_worker=False, run_experiment_worker=False)
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1:8787"))
        self.before = self.book.read()
        self.auth = app.state.identity
        self.password = secrets.token_urlsafe(24)
        self.auth.bootstrap("owner", self.password)
        session = self.client.get(BASE + "/session")
        self.assertIsNone(session.json()["user"])
        self.assertEqual(session.json()["mode"], "team")
        self.assertEqual(session.headers["cache-control"], "no-store")
        self.headers = {"X-Edge-CSRF":session.json()["csrf"]}

    def tearDown(self):
        self.assertEqual(self.book.read(), self.before)

    def post(self, op, payload, status=200, **headers):
        response = self.client.post(BASE + op, json=payload, headers=self.headers | headers)
        self.assertEqual(response.status_code, status, response.text[:160])
        self.assertNotIn(self.password, response.text)
        return response

    def test_cookie_flags_logout_revoke_and_bound_sessions(self):
        request = dict(username="owner", password=self.password)
        self.assertEqual(self.client.post(BASE+"/login", json=request).status_code, 403)
        self.post("/login", request, 403, Origin="https://example.invalid")
        self.post("/login", dict(request, role="admin"), 422)
        response = self.post("/login", request)
        cookies = response.headers.get_list("set-cookie")
        self.assertEqual(len(cookies), 2)
        self.assertTrue(all("httponly" in c.lower() and "samesite=strict" in c.lower() for c in cookies))
        user = response.json()["user"]
        access, refresh = self.client.cookies[ACCESS], self.client.cookies[REFRESH]
        for value in (access, refresh):
            self.assertNotIn(value, response.text)
        wrong = {"X-Edge-Session":"different"}
        self.post("/refresh", {}, 401, **wrong)
        self.post("/logout", {}, 401, **wrong)
        self.assertEqual(self.post("/refresh", {}).json()["user"], user)
        self.assertNotEqual(self.client.cookies[REFRESH], refresh)
        self.assertIsNone(self.auth.authenticate(access))
        active = self.client.cookies[ACCESS]
        self.post("/revoke", {"id":user["session_id"]})
        self.assertIsNone(self.auth.authenticate(active))
        self.assertNotIn(REFRESH, self.client.cookies)
        self.post("/login", request)
        self.client.cookies.delete(ACCESS)
        token = self.client.cookies[REFRESH]
        self.post("/logout", {})
        with self.assertRaises(Denied):
            self.auth.refresh(token)

    def test_protected_admin_and_password_flow(self):
        self.post("/login", dict(username="owner", password=self.password))
        info = dict(username="reader", role="analyst", password=secrets.token_urlsafe(20))
        created = self.post("/users", info, 201).json()["user"]
        self.post("/users", info, 409)
        self.post("/users/" + str(created["id"]), {"role":"trader"})
        self.post("/logout", {})
        reader = dict(username="reader", password=info["password"])
        self.assertEqual(self.post("/login", reader).json()["user"]["role"], "trader")
        self.post("/users", info, 403)
        self.assertEqual(self.client.get(BASE+"/history").status_code, 403)
        self.assertEqual(self.client.get(BASE+"/users").status_code, 403)
        change = dict(current_password=info["password"], new_password=secrets.token_urlsafe(20))
        self.post("/password", dict(change, current_password="mistake"), 403)
        self.post("/password", dict(change, new_password=info["password"]), 422)
        self.post("/password", change)
        self.assertNotIn(ACCESS, self.client.cookies)
        self.post("/login", reader, 401)
        self.post("/login", dict(reader, password=change["new_password"]))


if __name__ == "__main__":
    unittest.main()
