"""Temporary SQLite or isolated PostgreSQL tests for Margin Centre."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import unittest

from tests.python import test_fix_api as fix
from edgedesk.risk import margin_api, margin_store
from edgedesk.risk.margin_schema import journal
from sqlalchemy.exc import SQLAlchemyError
from starlette.websockets import WebSocketDisconnect

URL = margin_api.BASE
HOST = "http://127.0.0.1:8787"
WS = "ws://127.0.0.1:8787/ws/v1/margin"
T = 1800000000


class MarginAPITests(unittest.TestCase):
    def setUp(self):
        fix.fixture.PaperTests.setUp(self)
        self.c = self.client
        self.margin = self.c.app.state.margin
        self.margin.close()
        self.margin.clock = lambda:T

    def send(self, key, expected, action, preview=False, **kwargs):
        return self.c.post(URL+("/preview" if preview else ""), headers={
            "Idempotency-Key":key, "X-Edge-CSRF":self.token}, json=dict(expected=expected, action=action, **kwargs))

    def ok(self, *args, **kwargs):
        response = self.send(*args, **kwargs)
        self.assertEqual(response.status_code, 200, response.text[:220])
        return response.json()

    def test_transactional_preview_concurrent_admission_and_retry(self):
        before = self.store.read()
        trade = dict(symbol="INFY", qty=300)
        preview = self.ok("pre",0,"reserve",preview=True,**trade)
        self.assertEqual(preview["reserved"],750000)
        self.assertEqual(self.c.get(URL).json()["revision"],0)
        with ThreadPoolExecutor(3) as pool:
            answers = list(pool.map(lambda _:self.ok("one",0,"reserve",**trade),range(3)))
        self.assertEqual(sum(not a["replayed"] for a in answers),1)
        self.assertEqual(self.send("one",0,"reserve",symbol="INFY",qty=1).status_code,409)
        self.assertEqual(self.send("two",0,"reserve",**trade).status_code,409)
        self.assertEqual(self.send("three",1,"reserve",**trade).status_code,422)
        self.ok("fill",1,"fill",order=1,qty=100)
        self.ok("cancel",2,"cancel",order=1)
        self.assertEqual(self.c.get(URL).json()["market"],1000000)
        self.assertEqual(before["account"]["journal"],self.store.read()["account"]["journal"])

    def test_haircut_pledge_atomicity_and_history(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda key:self.send(key,0,"pledge",symbol="GILT",qty=80),("a","b")))
        self.assertEqual(sorted(x.status_code for x in results),[200,409])
        r = self.ok("cut",1,"haircut",symbol="GILT",bp=5000)
        self.assertEqual(r["eligible"],400000)
        self.assertEqual(r["history"][0]["collateral_change"],-320000)
        self.assertEqual(self.c.get(URL+"?before=2").json()["history"][0]["action"],"pledge")
        self.assertEqual(self.c.get(URL+"?shock=-2500&volatility=0&haircut=0").json()["scenario"]["change"],-100000)
        self.assertEqual(self.c.get(URL).json()["revision"],2)
        self.assertEqual(margin_store.Store(self.engine,"demo").run("other")["eligible"],0)
        self.assertEqual(margin_store.Store(self.engine,"other").run("personal")["eligible"],0)

    def test_deadline_survives_restart_escalates_once_and_recovers(self):
        self.ok("a",0,"reserve",symbol="INFY",qty=350)
        self.ok("b",1,"fill",order=1,qty=350)
        breached = self.ok("c",2,"mark",symbol="INFY",price=8000)
        self.assertEqual(breached["status"],"MARGIN_CALL")
        self.assertEqual(breached["shortfall"],260000)
        self.client_stack.close()
        app = fix.create_app(store=self.store, run_dashboard=False, run_risk_worker=False,
                             run_experiment_worker=False,run_close_worker=False,run_outbox_worker=False)
        with fix.TestClient(app,base_url=HOST) as client:
            self.c = client
            self.token = self.c.get(URL).json()["csrf"]
            service = app.state.margin
            service.clock = lambda:T+301
            service.scan()
            service.scan()
            restricted = self.c.get(URL).json()
            self.assertEqual(restricted["status"],"RESTRICTED")
            self.assertEqual(restricted["revision"],4)
            self.assertEqual(service.escalations,1)
            recovered = self.ok("d",4,"pledge",symbol="GILT",qty=50)
            self.assertEqual(recovered["status"],"RECOVERED")
            self.assertEqual(self.send("e",5,"release",symbol="GILT",qty=10).status_code,422)
            self.assertEqual(self.ok("d",4,"pledge",symbol="GILT",qty=50)["revision"],5)
            self.assertIn("edge_margin_escalations_total 1",self.c.get("/api/v1/ops/metrics").text)

    def test_read_only_fix_import_and_changed_revision(self):
        start = self.c.get(fix.BASE).json()
        def post(s, key, **body):
            return self.c.post(fix.BASE,headers={"X-Edge-CSRF":self.token,"Idempotency-Key":key},
                json=dict(session=s["session"],expected=s["incoming"],**body)).json()
        active = post(start,"login",action="logon")
        filled = post(active,"buy",**fix.BUY)
        epoch = filled["drop_copy"]["epoch"]
        self.assertEqual(self.send("stale",0,"import",epoch=epoch,fix_revision=1).status_code,409)
        r = self.ok("copy",0,"import",epoch=epoch,fix_revision=filled["recovery"]["revision"])
        self.assertEqual((r["market"],r["reserved"],r["initial"]),(400000,0,100000))
        self.assertEqual(self.c.get(fix.BASE).json(),filled)
        self.ok("change",1,"mark",symbol="INFY",price=9000)
        self.assertEqual(self.c.get(fix.BASE).json(),filled)
        self.assertEqual(self.c.get(fix.BASE+"/clearing").json()["outstanding"]["INR"],-400000)

    def test_replay_integrity_and_rollback(self):
        self.ok("one",0,"fund",amount=10000)
        original = margin_store.Book.record

        def interrupt(book,key,command,at,db=None):
            result = original(book,key,command,at,db)
            if db is not None:
                raise SQLAlchemyError("injected")
            return result

        with patch.object(margin_store.Book,"record",interrupt):
            self.assertEqual(self.send("two",1,"fund",amount=50000).status_code,503)
        self.assertEqual(self.c.get(URL).json()["capital"],1010000)
        self.ok("two",1,"fund",amount=50000)
        with self.engine.begin() as db:
            db.execute(journal.update().where(journal.c.revision==1).values(receipt={}))
        self.assertEqual(self.c.get(URL).status_code,503)
        self.assertEqual(self.send("bad",2,"reset").status_code,503)

    def test_websocket_refresh_and_command_rejection(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect(WS, headers={"origin":"https://example.org"}):
                pass
        with self.c.websocket_connect(WS,headers={"origin":HOST}) as ws:
            self.assertEqual(ws.receive_json()["revision"],0)
            self.ok("money",0,"fund",amount=100)
            self.assertEqual(ws.receive_json()["revision"],1)
            ws.send_json({"action":"reset"})
            self.assertEqual(ws.receive()["code"],1008)
        self.assertEqual(self.c.get(URL).json()["capital"],1000100)

    def test_roles_csrf_and_strict_commands(self):
        self.assertEqual(self.c.post(URL,json={}).status_code,403)
        for role in fix.team_access.ALL:
            for verb,path in (("GET",URL),("POST",URL),("POST",URL+"/preview")):
                self.assertEqual(fix.team_access.permitted(verb,path,role),role in ("admin","trader"))
        self.assertEqual(self.send("a",0,"fund",amount=True).status_code,422)
        self.assertEqual(self.send("b",0,"pledge",symbol="INFY",qty=1).status_code,422)
        self.assertEqual(self.send("c",0,"reset",owner="x").status_code,422)
        self.assertEqual(self.send("d",0,"deadline").status_code,422)
        self.assertEqual(self.send("e",0,"import",epoch="a"*32,fix_revision=1,snapshot={}).status_code,422)
        self.assertEqual(self.c.get(URL+"?shock=-10500").status_code,422)
        from fastapi import FastAPI
        offline = FastAPI()
        offline.include_router(margin_api.router(None,False,"token"))
        with fix.TestClient(offline) as c:
            self.assertEqual(c.get(URL).status_code,403)
