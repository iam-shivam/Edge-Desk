"""Integration boundaries between identity, dashboard, execution and approval services."""
from datetime import datetime
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import argon2
    import jwt
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install the optional dashboard test dependencies") from exc

from edgedesk.analytics import engine
from edgedesk.web.paper_api import create_app, PaperStore, database_engine, IST
from edgedesk.accounts import team_access as policy
from edgedesk.web import terminal

URL = "http://127.0.0.1:8787"
API = "/api/v1/"
AUTH = API + "auth/"
STAMP = datetime(2025, 2, 14, 10, 30, tzinfo=IST)


def host(book, team=True):
    return create_app(store=book, run_dashboard=False, team=team,
                      run_risk_worker=False, run_experiment_worker=False)


class AccessTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.engine = database_engine(Path(folder)/"test.sqlite3")
        self.addCleanup(self.engine.dispose)
        self.book = PaperStore(self.engine, clock=lambda:STAMP)
        self.app = host(self.book)
        self.client = self.enterContext(TestClient(self.app, base_url=URL))
        self.csrf = self.client.get(AUTH+"session").json()["csrf"]
        self.password = secrets.token_urlsafe(24)
        self.identity = self.app.state.identity
        self.identity.bootstrap("owner", self.password)

    def post(self, path, body):
        return self.client.post(API+path, headers={"X-Edge-CSRF":self.csrf,
                                "Idempotency-Key":secrets.token_hex(12)}, json=body)

    def test_margin_collateral_requires_an_independent_checker_and_current_book(self):
        self.login()
        self.add("trader")
        self.post("auth/logout",{})
        self.login("staff")
        command = dict(action="pledge",expected=0,symbol="GILT",qty=50)
        self.assertEqual(self.post("paper/margin", command).status_code,403)
        self.assertEqual(self.post("paper/margin/preview", command).json()["eligible"],450000)
        payload = dict(operation="margin",payload=command,revision=0)
        invalid = dict(payload,payload=dict(command,owner="owner"))
        self.assertEqual(self.post("approvals",invalid).status_code,422)
        first = self.post("approvals",payload).json()["item"]
        second = self.post("approvals",payload).json()["item"]
        self.assertEqual(self.client.get(API+"paper/margin").json()["eligible"],0)
        path = f"approvals/{first['id']}/approve"
        self.assertEqual(self.post(path,{}).status_code,403)
        self.post("auth/logout",{})
        self.login()
        approved = self.post(path,{})
        self.assertEqual(approved.status_code,200,approved.text[:160])
        self.assertEqual(approved.json()["item"]["receipt"]["collateral"]["eligible"],450000)
        self.assertEqual(self.client.get(API+"paper/margin").json()["eligible"],0)
        self.assertEqual(self.post(f"approvals/{second['id']}/approve",{}).status_code,409)
        self.assertTrue(self.client.get(API+"approvals").json()["items"][0]["margin_stale"])
        self.post("auth/logout",{})
        self.login("staff")
        self.assertEqual(self.client.get(API+"paper/margin").json()["eligible"],450000)
        self.assertEqual(self.post("paper/margin",dict(command,action="release",expected=1)).status_code,403)
        self.assertEqual(self.post("paper/margin",dict(action="haircut",symbol="GILT",bp=0,
                                                       expected=1)).status_code,403)

    def test_fix_simulations_are_scoped_to_each_trader(self):
        path = "paper/fix"
        self.assertEqual(self.client.get(API+path).status_code, 401)
        url = "ws://127.0.0.1:8787/ws/v1/fix"
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(url,headers={"origin":URL}):
                pass
        self.login()
        self.add("trader")
        owner = self.client.get(API+path).json()
        cmd = dict(action="logon", session=owner["session"], expected=1)
        self.assertEqual(self.post(path,cmd).json()["stage"],"ACTIVE")
        self.assertEqual(self.post(path,dict(session=owner["session"], expected=2, action="new",
                         symbol="INFY", side="1", kind="2", tif="1", qty=40, price=10000)).status_code,200)
        book = self.client.get(API+path+"/clearing").json()
        self.assertEqual(book["outstanding"]["INFY"], 40)
        self.assertEqual(self.client.get(API+"paper/lifecycle").json()["epoch"],book["epoch"])
        self.assertEqual(self.client.get(API+"paper/accounting").json()["epoch"],book["epoch"])
        margin = self.post("paper/margin",dict(expected=0, action="fund", amount=12345)).json()
        self.assertEqual(margin["capital"], 1012345)
        self.post("auth/logout",{})
        self.login("staff")
        trader = self.client.get(API+path).json()
        self.assertNotEqual(trader["session"],owner["session"])
        with self.client.websocket_connect(url,headers={"origin":URL}) as ws:
            page = ws.receive_json()
            self.assertEqual(page["epoch"],trader["drop_copy"]["epoch"])
            self.assertNotEqual(page["epoch"],owner["drop_copy"]["epoch"])
        self.assertFalse(trader["trace"])
        self.assertEqual(self.client.get(API+"paper/lifecycle?epoch="+book["epoch"]).status_code,409)
        self.assertEqual(self.client.get(API+"paper/lifecycle").json()["tail"],0)
        self.assertEqual(self.client.get(API+"paper/accounting?epoch="+book["epoch"]).status_code,409)
        self.assertEqual(self.client.get(API+"paper/accounting").json()["tail"],0)
        self.assertEqual(self.client.get(API+path+"/clearing").json()["executions"], [])
        self.assertEqual(self.client.get(API+"paper/margin").json()["capital"], 1000000)
        with self.client.websocket_connect("ws://127.0.0.1:8787/ws/v1/margin",headers={"origin":URL}) as ws:
            self.assertEqual(ws.receive_json()["revision"],0)
        self.assertEqual(self.client.get(API+path+"/clearing?epoch="+book["epoch"]).status_code,409)
        self.assertEqual(self.post(path,cmd).status_code,409)

    def test_release_queue_is_read_only_for_auditors(self):
        path="ops/governance"
        self.assertEqual(self.client.get(API+path).status_code,401)
        self.login()
        with patch("edgedesk.operations.operations_api.governance.summary",return_value={"configured":False}):
            self.assertTrue(self.client.get(API+path).json()["can_review"])
            self.add("auditor")
            self.post("auth/logout",{})
            self.login("staff")
            queue=self.client.get(API+path).json()
            self.assertFalse(queue["can_review"])
            self.assertIsNone(queue["csrf"])
            self.assertEqual(self.post(path+"/decision",{}).status_code,403)
        for role in policy.ALL:
            self.assertEqual(policy.permitted("POST",API+path+"/decision",role),role in {"admin","risk"})

    def login(self, username="owner"):
        r = self.post("auth/login", dict(username=username, password=self.password))
        self.assertEqual(r.status_code, 200)
        return r.json()["user"]

    def add(self, role):
        r = self.post("auth/users", dict(username="staff", password=self.password, role=role))
        self.assertEqual(r.status_code, 201)
        return r.json()["user"]

    def test_depth_is_scoped_to_book_roles_and_traders(self):
        path = API + "paper/depth?symbol=INFY"
        socket = "ws://127.0.0.1:8787/ws/v1/depth?symbol=INFY"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(API+"paper/routing?symbol=INFY").status_code,401)
        self.assertEqual(self.client.get(API+"paper/surveillance").status_code,401)
        self.assertEqual(self.client.get(API+"paper/recovery?symbol=INFY").status_code, 401)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(socket, headers={"origin":URL}):
                pass
        self.login()
        self.add("auditor")
        self.post("auth/logout", {})
        self.login("staff")
        self.assertEqual(self.client.get(path).status_code, 200)
        with self.client.websocket_connect(socket, headers={"origin":URL}) as ws:
            self.assertEqual(ws.receive_json()["symbol"], "INFY")
        self.assertEqual(self.post("paper/exchange", {}).status_code, 403)
        self.assertEqual(self.post("paper/algorithms", {}).status_code, 403)
        self.assertEqual(self.post("paper/algorithms/control", {}).status_code, 403)
        self.assertEqual(self.client.get(API+"paper/routing?symbol=INFY").status_code,200)
        self.assertEqual(self.post("paper/routing",{}).status_code,403)
        self.assertEqual(self.post("paper/routing/mode",{}).status_code,403)
        self.assertEqual(self.client.get(API+"paper/surveillance").status_code,200)
        self.assertEqual(self.client.get(API+"paper/liquidity?symbol=INFY").status_code,200)
        self.assertEqual(self.post("paper/liquidity",{}).status_code,403)
        self.assertEqual(self.post("paper/surveillance/review",{}).status_code,403)
        self.assertEqual(self.client.get(API+"paper/algorithms?symbol=INFY").status_code, 200)
        self.assertEqual(self.client.get(API+"paper/recovery?symbol=INFY").status_code, 200)
        self.assertEqual(self.client.get(API+"paper/execution-quality?symbol=INFY").status_code, 200)
        self.assertEqual(self.post("paper/recovery/drill", {}).status_code, 403)

    def test_public_shell_and_protected_surfaces(self):
        doc = self.client.get("/").text
        self.assertIn('data-team="true"', doc)
        self.assertIn("TEAM WORKSPACE", doc)
        self.assertNotIn("PERSONAL WORKSPACE", doc)
        self.assertNotIn(self.password, doc)
        self.assertTrue(self.client.get("/access.js").is_success)
        self.assertEqual(self.client.get(API+"health").status_code, 200)
        for path in ("/api/state", "/api/health", "/api/nse", "/openapi.json", API+"risk",
                     API+"paper", API+"stream", API+"replay", API+"posttrade", API+"experiments",
                     API+"approvals", AUTH+"sessions"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("ws://127.0.0.1:8787/ws/v1/stream", headers={"origin":URL}):
                pass
        self.assertEqual(self.client.post(AUTH+"login", json={}).status_code, 403)
        self.assertEqual(self.client.post(AUTH+"login", json={}, headers={
            "origin":"http://localhost:8000", "X-Edge-CSRF":self.csrf}).status_code, 403)

    def test_stale_tab_and_no_direct_approval_bypass(self):
        one = self.login()
        self.add("risk")
        two = self.login("staff")
        self.assertNotEqual(one["session_id"], two["session_id"])
        self.assertEqual(self.client.get(API+"paper", headers={"X-Edge-Session":one["session_id"]}).status_code, 401)
        for path in policy.PROTECTED:
            self.assertEqual(self.post(path[len(API):], {}).status_code, 403, path)
        self.assertEqual(self.post("paper/order", {}).status_code, 403)
        self.assertFalse(self.book.read()["account"]["halted"])
        self.assertEqual(self.post("paper/halt", {"enabled":True}).status_code, 200)
        self.assertEqual(self.post("paper/halt", {"enabled":False}).status_code, 200)

    def test_trader_can_stop_but_needs_risk_to_resume(self):
        self.login()
        self.add("trader")
        self.login("staff")
        self.assertEqual(self.client.get(API+"paper/surveillance/model").status_code,403)
        self.assertEqual(self.post("paper/surveillance/policy",{}).status_code,403)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("ws://127.0.0.1:8787/ws/v1/surveillance",
                                               headers={"origin":URL}):
                pass
        self.assertEqual(self.post("paper/order", dict(symbol="INFY", kind="MARKET",
                         qty=1, side="BUY")).status_code, 200)
        self.assertEqual(self.post("paper/halt", {"enabled":True}).status_code, 200)
        self.assertEqual(self.post("paper/halt", {"enabled":False}).status_code, 403)
        self.assertTrue(self.book.read()["account"]["halted"])
        self.assertEqual(self.post("posttrade/audit", {}).status_code, 403)
        self.assertEqual(self.post("auth/users", {}).status_code, 403)

    def test_surveillance_policy_needs_different_checker(self):
        self.login()
        self.add("risk")
        path = "paper/surveillance/policy"
        cfg = dict(rejections=6, cutoff=61, volume_multiple=4, fast_seconds=9)
        p = dict(op="propose", config=cfg, version=1, note="Review synthetic replay")
        self.assertEqual(self.post(path,p).status_code,200)
        decision = dict(op="approve", version=2, note="Reviewed both thresholds")
        self.assertEqual(self.post(path,decision).status_code,409)
        self.login("staff")
        self.assertEqual(self.post(path,decision).status_code,200)
        active = self.client.get(API+"paper/surveillance/model").json()["active"]
        self.assertEqual((active["maker"],active["checker"]), ("owner","staff"))

    def test_analyst_receives_market_data_only(self):
        self.login()
        self.add("analyst")
        self.login("staff")
        with patch.dict(terminal.STATE, {"journal":{"test":"private"}, "data":{"INFY":{}},
                                      "ledger":{"private":True}, "bots":{"private":True}}):
            seen = self.client.get("/api/state").json()
            self.assertIn("INFY", seen["data"])
            for k in ("journal", "ledger", "bots"):
                self.assertNotIn(k, seen)
        for name in ("paper","posttrade","approvals","stream","risk","auth/history","auth/users"):
            self.assertEqual(self.client.get(API+name).status_code, 403)
        self.assertEqual(self.client.get(API+"experiments").status_code, 200)

    def test_auditor_read_only_and_revoked_socket(self):
        self.login()
        self.add("auditor")
        me = self.login("staff")
        for name in ("paper", "approvals", "posttrade", "experiments", "auth/history"):
            self.assertEqual(self.client.get(API+name).status_code, 200)
        for name in ("paper/tick","paper/halt","posttrade/audit","experiments","risk/retry",
                     "replay/save","approvals","auth/users"):
            self.assertEqual(self.post(name, {}).status_code, 403)
        with self.client.websocket_connect("ws://127.0.0.1:8787/ws/v1/stream", headers={"origin":URL}) as ws:
            self.assertIn("session", ws.receive_json())
            self.assertEqual(self.post("auth/revoke", {"id":me["session_id"]}).status_code, 200)
            self.app.state.stream.bus.publish(dict(type="quote", symbol="INFY", key="after-revoke", price=1))
            with self.assertRaises(WebSocketDisconnect) as closed:
                for _ in range(3):
                    ws.receive_json()
            self.assertEqual(closed.exception.code, 1008)
        self.assertEqual(self.client.get(API+"stream").status_code, 401)

    def test_personal_mode_refuses_provisioned_store(self):
        with self.assertRaisesRegex(RuntimeError, "team identities"):
            with TestClient(host(self.book, team=False), base_url=URL):
                pass


class WorkspaceTests(unittest.TestCase):
    def test_terminal_setup_prompts_only_for_the_first_admin(self):
        password = secrets.token_urlsafe(22)
        with TemporaryDirectory() as d, patch.object(policy, "ROOT", Path(d)), patch.dict(os.environ, {}, clear=True), \
                patch("builtins.input", return_value="owner") as username, patch("builtins.print"), \
                patch.object(policy, "getpass", return_value=password) as password_prompt:
            policy.initialize_team("demo", "training", False)
            policy.initialize_team("demo", "training", False)
            with self.assertRaisesRegex(ValueError, "already has an administrator"):
                policy.initialize_team("demo", "training", True)
            username.assert_called_once()
            self.assertEqual(password_prompt.call_count, 2)
            db = policy.workspace_engine("training")
            try:
                with TestClient(host(PaperStore(db)), base_url=URL) as client:
                    csrf = client.get(AUTH+"session").json()["csrf"]
                    r = client.post(AUTH+"login", headers={"X-Edge-CSRF":csrf},
                                    json=dict(username="owner", password=password))
                    self.assertEqual(r.json()["user"]["role"], "admin")
            finally:
                db.dispose()

    def test_separate_workspace_per_database(self):
        with TemporaryDirectory() as d, patch.object(policy, "ROOT", Path(d)), patch.dict(os.environ, {}, clear=True):
            for name in ("../bad", "test/a", "123", "xx--s", "A", ""):
                with self.assertRaises(ValueError):
                    policy.workspace_engine(name)
            for name, expected in (("desk_a",0), ("desk_b",0), ("desk_a",1)):
                db = policy.workspace_engine(name)
                try:
                    book = PaperStore(db,clock=lambda:STAMP)
                    book.start()
                    self.assertEqual(book.read()["revision"], expected)
                    if name == "desk_a" and not expected:
                        book.submit("stop",dict(action="halt",enabled=True))
                finally:
                    db.dispose()

    def test_isolated_scan_never_reads_personal_journal_or_db(self):
        with patch.object(engine, "journal") as journal, patch.object(engine, "fetch", side_effect=ValueError), \
                patch.object(engine.time, "sleep"), patch.object(engine, "alert") as alert, \
                patch.object(engine, "LOCAL", None):
            result = engine.scan("kite", 1, ["telegram"], isolated=True)
            self.assertEqual(result["journal"], {})
            journal.assert_not_called()
            alert.assert_not_called()

    def test_unknown_permissions_fail_closed(self):
        for method in ("GET", "POST", "DELETE"):
            for role in policy.ALL:
                self.assertFalse(policy.permitted(method, "/api/v1/unknown", role))
                self.assertFalse(policy.permitted(method, "/api/v1/paper/limits", role))
        self.assertFalse(policy.permitted("GET", "/api/state", "guest"))


if __name__ == "__main__":
    unittest.main()
