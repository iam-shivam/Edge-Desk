"""No live data, keys or personal book required for the gateway tests."""
import os
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
    from edgedesk.accounts import team_access
    from edgedesk.trading import fix_api
    from edgedesk.web.paper_api import create_app
    from tests.python import test_paper_api as fixture
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install optional Paper Desk dependencies") from exc

BASE = "/api/v1/paper/fix"
BUY = dict(action="new", symbol="INFY", side="1", qty=100, kind="2", tif="1", price=10000)


class FixApiTests(unittest.TestCase):
    def setUp(self):
        fixture.PaperTests.setUp(self)
        self.c, self.book = self.client, self.store
        self.state = self.c.get(BASE).json()

    def post(self, body, key, state=None):
        state = state or self.state
        return self.c.post(BASE, headers={"X-Edge-CSRF": state["csrf"], "Idempotency-Key": key},
                           json=dict(session=state["session"], expected=state["incoming"], **body))

    def send(self, body, key):
        r = self.post(body, key)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.state = r.json()
        return self.state

    def test_command_boundary_and_retries(self):
        self.assertEqual(self.state["stage"], "NEW")
        self.assertEqual(self.c.post(BASE, json={}).status_code, 403)
        self.assertEqual(self.c.post(BASE+"/probe", json={}).status_code, 403)
        self.assertEqual(self.post(BUY, "buy").status_code, 409)
        before = self.book.read()
        start = self.send({"action":"logon"}, "start")
        self.assertEqual(self.post(dict(BUY, host="example.org"), "host").status_code, 422)
        self.assertEqual(self.post(dict(BUY, qty=True), "qty").status_code, 422)
        self.send(BUY, "buy")
        retry = self.post(BUY, "buy", start).json()
        self.assertTrue(retry["replayed"])
        self.assertEqual(retry["orders"], self.state["orders"])
        self.assertEqual(self.post(dict(BUY, qty=1), "buy").status_code, 409)
        self.assertEqual(self.post(BUY, "stale", start).status_code, 409)
        self.send(dict(action="flow", qty=10, side="2", symbol="INFY"), "flow")
        self.send(dict(action="cancel", original="C00002"), "cancel")
        self.assertEqual(self.state["orders"][0]["filled"], 50)
        self.assertEqual(self.state["summary"]["reserved"], 0)
        self.assertTrue(self.state["integrity"]["ok"])
        self.assertEqual(self.book.read()["revision"], before["revision"])
        self.assertEqual(self.book.read()["account"]["journal"], before["account"]["journal"])

    def test_concurrent_duplicate_has_one_financial_effect(self):
        self.send({"action":"logon"}, "start")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.post(BUY, "one").json(), range(4)))
        self.assertEqual(sum(not r["replayed"] for r in results), 1)
        for r in results:
            self.assertEqual(len(r["orders"]), 1)
            self.assertEqual(r["orders"][0]["filled"], 40)
            self.assertEqual(r["summary"]["reserved"], 600000)

    def test_session_rotation_and_expiry(self):
        old = self.send(dict(action="logon"), "logon")
        self.send(BUY, "send")
        self.send(dict(action="logout"), "logout")
        self.assertEqual(self.post(BUY, "later").status_code, 409)
        fresh = self.send(dict(action="reset"), "clear")
        self.assertNotEqual(old["session"], fresh["session"])
        self.assertFalse(fresh["orders"])
        self.assertEqual(self.post(BUY, "old", old).status_code, 409)
        with patch.object(fix_api, "IDLE", -1):
            self.assertEqual(self.post(dict(action="logon"), "expired").status_code, 409)

    def test_tcp_probe_is_independent(self):
        self.send(dict(action="logon"), "start")
        self.send(BUY, "buy")
        r = self.c.post(BASE+"/probe", headers={"X-Edge-CSRF":self.state["csrf"],
                        "Idempotency-Key":"probe"}, json={})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["fills"], [40, 10])
        self.assertEqual(self.c.get(BASE).json(), self.state)
        self.assertEqual(self.c.post(BASE+"/probe", headers={"X-Edge-CSRF":self.state["csrf"],
                         "Idempotency-Key":"external"}, json={"host":"example.org"}).status_code, 422)

    def test_demo_only_and_trade_permission(self):
        for role in team_access.ALL:
            allowed = role in ("admin","trader")
            self.assertEqual(team_access.permitted("GET", BASE, role), allowed)
            self.assertEqual(team_access.permitted("POST", BASE, role), allowed)
            self.assertEqual(team_access.permitted("POST", BASE+"/probe", role), allowed)
            self.assertEqual(team_access.permitted("GET", BASE+"/revision", role), allowed)
            self.assertEqual(team_access.permitted("POST", BASE+"/recovery", role), allowed)
            self.assertEqual(team_access.permitted("GET", BASE+"/drop-copy", role), allowed)
            self.assertEqual(team_access.permitted("POST", BASE+"/preview", role), allowed)
        from fastapi import FastAPI
        sample = FastAPI()
        sample.include_router(fix_api.router("token", enabled=False))
        with TestClient(sample) as c:
            self.assertEqual(c.get(BASE).status_code,403)
            self.assertEqual(c.get(BASE+"/revision").status_code,403)

    def test_new_app_restores_book_and_idempotency_key(self):
        first = self.send({"action":"logon"}, "logon")
        saved = self.send(BUY, "buy")
        self.client_stack.close()
        app = create_app(store=self.book, run_dashboard=False, run_outbox_worker=False,
                         run_risk_worker=False, run_close_worker=False, run_experiment_worker=False)
        with TestClient(app, base_url="http://127.0.0.1:8787") as restarted:
            fresh = restarted.get(BASE).json()
            self.assertEqual(fresh["recovery"]["restores"], 1)
            self.assertEqual(fresh["session"], first["session"])
            self.assertEqual(fresh["journal"], saved["journal"])
            self.assertEqual(fresh["reconciliation"]["shares"], 40)
            self.assertEqual(restarted.get(BASE+"/revision").json()["revision"], fresh["recovery"]["revision"])
            retry = restarted.post(BASE, headers={"X-Edge-CSRF":fresh["csrf"],"Idempotency-Key":"buy"},
                                   json=dict(session=first["session"],expected=first["incoming"],**BUY))
            self.assertTrue(retry.json()["replayed"])
            self.assertEqual(retry.json()["orders"], saved["orders"])
            self.assertEqual(retry.json()["recovery"], fresh["recovery"])
            with patch.object(fix_api, "IDLE", -1):
                rotated = restarted.get(BASE).json()
            self.assertNotEqual(rotated["session"],first["session"])
            self.assertEqual(rotated["journal"],saved["journal"])

    def test_recovery_drill_is_scoped_and_respects_csrf(self):
        self.send({"action":"logon"}, "logon")
        self.send(BUY, "buy")
        url = BASE+"/recovery"
        headers = {"X-Edge-CSRF":self.state["csrf"],"Idempotency-Key":"drill"}
        self.assertEqual(self.c.post(url, json={}).status_code, 403)
        self.assertEqual(self.c.post(url, headers=headers, json={"host":"example.org"}).status_code, 422)
        r = self.c.post(url, headers=headers, json={})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["recovery"]["recovered"], 1)
        self.assertEqual(self.c.get(BASE).json(), self.state)

    def test_restart_repairs_only_the_report_after_interrupted_delivery(self):
        from edgedesk.trading.fix_store import Store
        from edgedesk.trading import fix_wire as wire
        self.send({"action":"logon"}, "logon")
        self.send(BUY, "buy")

        def lose_report(book):
            s = book.session
            s.drop_once = True
            s.receive(wire.encode("U1",s.incoming,{11:"FLOW",54:2,55:"INFY",38:10}))

        saved, _ = Store(self.book.engine,"demo").run("personal",lose_report)
        before = saved.session.snapshot()
        self.assertEqual(before["reconciliation"]["exceptions"],1)
        self.client_stack.close()
        app = create_app(store=self.book, run_dashboard=False, run_outbox_worker=False,
                         run_risk_worker=False, run_close_worker=False, run_experiment_worker=False)
        with TestClient(app, base_url="http://127.0.0.1:8787") as restarted:
            fresh = restarted.get(BASE).json()
            self.assertEqual(fresh["recovery"]["recovered"],1)
            self.assertEqual(fresh["reconciliation"]["exceptions"],0)
            self.assertEqual(fresh["reconciliation"]["shares"],50)
            for key in ("journal","positions","summary","incoming","outgoing"):
                self.assertEqual(fresh[key],before[key])
            self.assertEqual(restarted.get(BASE).json(),fresh)

    def test_damaged_book_is_never_replaced(self):
        from edgedesk.trading.fix_store import sessions
        self.send({"action":"logon"}, "logon")
        with self.book.engine.begin() as db:
            db.execute(sessions.update().values(digest="bad"))
        self.assertEqual(self.c.get(BASE).status_code,503)
        self.assertEqual(self.post(dict(action="reset"), "clear").status_code,503)

    def test_preview_commit_and_concurrent_replay(self):
        self.send(dict(action="logon"),"logon")
        first = self.send(BUY,"order")
        ref = first["drop_copy"]["events"][0]["execution"]
        correct = dict(action="correct",execution=ref,price=9995,qty=40,reason="Price error")
        headers = {"Idempotency-Key":"preview","X-Edge-CSRF":first["csrf"]}
        url = BASE+"/preview"
        body = dict(session=first["session"],expected=first["incoming"],**correct)
        self.assertEqual(self.c.post(url,json=body).status_code,403)
        result = self.c.post(url,json=body,headers=headers)
        self.assertEqual(result.status_code,200,result.text[:200])
        self.assertEqual(result.json()["after"]["available"],9000200)
        self.assertEqual(self.c.get(BASE).json(),first)
        self.assertEqual(self.post(dict(correct,price=9999),"tick").status_code,422)
        self.assertEqual(self.post(dict(correct,price=10005),"bad").status_code,409)
        self.assertEqual(self.c.get(BASE).json(),first)
        with ThreadPoolExecutor(max_workers=3) as pool:
            copies = list(pool.map(lambda _:self.post(correct,"apply",first).json(),range(3)))
        self.assertEqual(sum(not r["replayed"] for r in copies),1)
        self.state = copies[0]
        self.assertEqual(self.state["summary"],result.json()["after"])
        self.assertEqual(self.post(correct,"stale").status_code,409)
        last = self.state["drop_copy"]["events"][0]
        self.assertEqual(last["ref"],ref)
        final = self.send(dict(action="bust",execution=last["execution"],reason="Venue reversal"),"bust")
        self.assertEqual(final["summary"]["available"],10000000)
        self.assertEqual(final["drop_copy"]["active"],0)
        self.assertTrue(final["integrity"]["ok"])

    def test_drop_copy_is_read_only_resume_and_reset(self):
        from starlette.websockets import WebSocketDisconnect
        from edgedesk.trading.fix_wire import decode
        url = "ws://127.0.0.1:8787/ws/v1/fix"
        headers = {"origin":"http://127.0.0.1:8787"}
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect(url,headers={"origin":"http://example.org"}):
                pass
        self.send(dict(action="logon"),"logon")
        with self.c.websocket_connect(url,headers=headers) as ws:
            start = ws.receive_json()
            self.assertEqual(start["cursor"],0)
            self.send(BUY,"order")
            page = ws.receive_json()
            self.assertEqual(page["risk"]["gross"],1000000)
            self.assertNotIn("csrf",page)
            self.assertNotIn("session",page)
            self.assertEqual(decode(page["frames"][0].encode())[56],"DROP")
            ws.send_json(dict(action="bust"))
            with self.assertRaises(WebSocketDisconnect) as rejected:
                ws.receive_json()
            self.assertEqual(rejected.exception.code,1008)
        self.send(dict(action="mark",symbol="INFY",price=2500),"stress")
        self.send(dict(action="flow",symbol="INFY",qty=10,side="2"),"flow")
        resume = "?epoch="+page["epoch"]+"&after=1"
        with self.c.websocket_connect(url+resume,headers=headers) as ws:
            frame = ws.receive_json()
            self.assertEqual(frame["risk"]["level"],"BREACH")
            self.assertEqual(len(frame["frames"]),1)
            self.assertEqual(frame["cursor"],2)
            self.assertFalse(frame["reset"])
        self.assertEqual(self.c.get(BASE+"/drop-copy"+resume).json(),frame)
        self.assertEqual(self.c.get(BASE).json(),self.state)
        self.send(dict(action="reset"),"reset")
        fresh = self.c.get(BASE+"/drop-copy"+resume).json()
        self.assertTrue(fresh["reset"])
        self.assertNotEqual(fresh["epoch"],page["epoch"])
        self.assertEqual(fresh["frames"],[])
