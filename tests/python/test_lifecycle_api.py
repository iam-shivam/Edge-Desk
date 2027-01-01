"""HTTP and crash-recovery tests. SQLite or a separate PostgreSQL test schema."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from tests.python import test_fix_api as fix
from edgedesk.settlement import lifecycle_api, lifecycle_outbox, lifecycle_worker, lifecycle_store
from edgedesk.settlement.lifecycle_schema import events, heads
from edgedesk.trading.paper_store import Conflict
from sqlalchemy.exc import SQLAlchemyError

URL = lifecycle_api.BASE
CLEAR = fix.BASE + "/clearing"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        fix.FixApiTests.setUp(self)
        self.worker = self.c.app.state.lifecycle
        self.worker.close()
        self.send({"action":"logon"}, "login")
        self.epoch = self.state["drop_copy"]["epoch"]

    post = fix.FixApiTests.post
    send = fix.FixApiTests.send

    def read(self, epoch=None):
        r = self.c.get(URL, params={"epoch":epoch} if epoch else {})
        self.assertEqual(r.status_code, 200, r.text[:240])
        return r.json()

    def post_control(self, state, action, key):
        return self.c.post(URL, json=dict(action=action,expected=state["version"],epoch=state["epoch"]),
            headers={"X-Edge-CSRF":state["csrf"],"Idempotency-Key":key})

    def control(self, state, action, key):
        response = self.post_control(state, action, key)
        self.assertEqual(response.status_code,200,response.text[:200])
        return response.json()

    def clear(self, key, **data):
        c = self.c.get(CLEAR).json()
        response = self.c.post(CLEAR,json=dict(epoch=c["epoch"],expected=c["revision"],**data),
            headers={"Idempotency-Key":key,"X-Edge-CSRF":self.token})
        self.assertEqual(response.status_code,200,response.text[:200])
        return response.json()

    def first_batch(self):
        self.send(fix.BUY,"buy")
        due = self.c.get(CLEAR).json()["pending"][0]["due"]
        self.clear("lock", action="lock", due=due)
        self.worker.scan()
        return dict(day=due,batch=1)

    def test_partial_settlement_interrupt_and_idempotent_restart(self):
        batch = self.first_batch()
        first = self.read()
        self.assertEqual(first["phase"],"CURRENT")
        self.assertEqual(first["risk"]["market"],400000)
        self.assertEqual(first["risk"]["reserved"],150000)
        self.control(first,"interrupt","arm")
        self.clear("half",action="deliver",percent=50,**batch)
        self.worker.scan()
        r = self.read()
        self.assertEqual((r["phase"],r["applied"]-r["ack"]),("PAUSED",1))
        self.assertEqual(r["settled"],dict(INFY=20,INR=-200000))
        self.assertEqual(r["outstanding"],r["settled"])
        self.assertEqual(r["risk"],first["risk"])
        self.assertEqual(r["settled_cash"],9800000)
        self.assertEqual(r["timeline"][-1]["orders"],["P000001"])
        self.assertEqual(r["timeline"][-1]["trade_ids"],r["timeline"][1]["trade_ids"])
        self.assertEqual(len(set(event["event_id"] for event in r["timeline"])),r["tail"])
        self.control(r,"resume","resume")
        restarted = lifecycle_worker.Worker(self.engine,"demo")
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda w:w.scan(),(self.worker,restarted)))
        after = self.read()
        self.assertEqual((after["ack"],after["applied"]),(r["tail"],r["tail"]))
        self.assertEqual(after["settled"],r["settled"])
        self.assertTrue(self.control(r,"resume","resume")["replayed"])
        self.assertEqual(self.post_control(r,"reject","resume").status_code,409)
        self.assertEqual(self.post_control(first,"reject","stale").status_code,409)
        self.assertEqual(self.c.get("/api/v1/paper/margin").json()["market"],0)

    def test_real_unacknowledged_commit_two_consumers_and_atomic_abort(self):
        self.send(fix.BUY,"buy")
        step = lambda:self.worker.step("personal",self.epoch)
        self.assertEqual(step(),"apply")
        self.assertEqual(step(),"ack")
        with patch.object(lifecycle_worker,"save",side_effect=SQLAlchemyError("fault")):
            with self.assertRaises(SQLAlchemyError):
                step()
        self.assertEqual(self.read()["applied"],1)
        self.assertEqual(step(),"apply")
        self.assertEqual(self.read()["phase"],"ACK_PENDING")
        worker = lifecycle_worker.Worker(self.engine,"demo")
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda _:worker.step("personal",self.epoch),range(3)))
        self.assertEqual(results.count("ack"),1)
        self.assertEqual(results.count("apply"),0)
        self.assertEqual(self.read()["positions"]["INFY"],dict(qty=40,cost=400000))

    def test_rejection_backoff_quarantine_and_retry_keep_order(self):
        self.control(self.read(),"reject","arm")
        self.send(fix.BUY,"buy")
        clock = int(lifecycle_worker.time())+1
        worker = lifecycle_worker.Worker(self.engine,"demo",lambda:clock)
        for advance in (0,1,2):
            clock += advance
            worker.scan()
            worker.scan()
        dead = self.read()
        self.assertEqual((dead["ack"],dead["attempts"],dead["phase"]),(0,3,"DEAD_LETTER"))
        self.assertEqual(worker.counts["retry"],2)
        self.send(dict(action="cancel",original="C00002"),"cancel")
        worker.scan()
        self.assertEqual(self.read()["ack"],0)
        self.control(self.read(),"resume","retry")
        worker.scan()
        r = self.read()
        self.assertEqual((r["tail"],r["phase"],r["risk"]["reserved"]),(3,"CURRENT",0))
        self.assertEqual(r["orders"]["P000001"]["status"],"CANCELLED")
        self.assertEqual(r["risk"]["market"],400000)

    def test_failed_delivery_mark_correction_and_reversal(self):
        batch = self.first_batch()
        self.clear("fail",action="fail",reason="Settlement outage",**batch)
        self.worker.scan()
        self.assertFalse(self.read()["settled"])
        self.clear("retry", action="deliver", percent=100,**batch)
        self.send(dict(action="cancel",original="C00002"),"cancel")
        original = self.state["drop_copy"]["events"][0]["execution"]
        self.send(dict(action="correct",execution=original,qty=40,price=9995,reason="Price error"),"correct")
        corrected = self.state["drop_copy"]["events"][0]["execution"]
        self.send(dict(action="mark",symbol="INFY",price=9500),"mark")
        self.worker.scan()
        r = self.read()
        self.assertEqual(r["outstanding"],{"INR":200})
        self.assertEqual((r["risk"]["market"],r["risk"]["unrealized"]),(380000,-19800))
        self.send(dict(action="bust",execution=corrected,reason="Venue reversal"),"bust")
        self.worker.scan()
        r = self.read()
        self.assertEqual(r["outstanding"],dict(INR=400000,INFY=-40))
        self.assertEqual(r["risk"]["market"],0)
        self.assertTrue(all(r["checks"].values()))
        refs = [e["root"] for e in r["timeline"] if "root" in e]
        self.assertEqual(refs,[original]*3)
        self.assertEqual({tid for event in r["timeline"] for tid in event["trade_ids"]},
                         {self.epoch+"/"+original})
        old = self.c.get(CLEAR).json()
        rebuilt = self.control(r,"rebuild","repair")
        self.assertEqual(rebuilt["risk"],r["risk"])
        self.assertEqual(self.c.get(CLEAR).json(),old)

    def test_rebuild_only_projection_and_verify_source(self):
        self.send(fix.BUY,"buy")
        self.worker.scan()
        with self.engine.begin() as db:
            db.execute(heads.update().values(proof="mismatch"))
        r = self.read()
        self.assertEqual(r["phase"],"DRIFT")
        self.assertEqual(self.post_control(r,"interrupt","drill").status_code,409)
        self.assertEqual(self.post_control(r,"reject","reject").status_code,409)
        repaired = self.control(r,"rebuild","fix")
        self.assertEqual(repaired["phase"],"CURRENT")
        with self.engine.begin() as db:
            db.execute(events.update().where(events.c.seq==1).values(envelope={"version":9}))
        self.assertEqual(self.c.get(URL).status_code,503)
        self.assertEqual(self.post_control(repaired,"rebuild","bad").status_code,503)

    def test_publication_rolls_back_with_fix_and_clearing(self):
        original = lifecycle_outbox.append
        def interrupt(db,scope,h,event,created):
            original(db,scope,h,event,created)
            if event["kind"]=="fill":
                raise SQLAlchemyError("outbox interrupted")
        with patch.object(lifecycle_outbox,"append",interrupt):
            self.assertEqual(self.post(fix.BUY,"buy").status_code,503)
        self.assertEqual(self.read()["tail"],0)
        self.assertEqual(self.c.get(CLEAR).json()["revision"],0)
        self.assertFalse(self.c.get(fix.BASE).json()["orders"])
        self.send(fix.BUY,"buy")
        self.assertEqual(self.read()["tail"],2)

    def test_isolation_recovery_hold_permissions_and_no_forged_events(self):
        self.send(fix.BUY,"buy")
        with patch.object(lifecycle_worker.interlock,"require_open",side_effect=Conflict("hold")):
            with self.assertRaises(Conflict):
                self.worker.scan()
        self.assertEqual(self.read()["ack"],0)
        self.worker.scan()
        old = self.read()
        self.send(dict(action="reset"),"reset")
        self.assertEqual(self.read()["tail"],0)
        self.assertTrue(self.read(self.epoch)["archived"])
        self.assertEqual(self.read(self.epoch)["risk"],old["risk"])
        with self.assertRaises(Conflict):
            lifecycle_store.run(self.engine,"demo","other",self.epoch)
        self.assertEqual(self.c.post(URL,json={}).status_code,403)
        self.assertEqual(self.post_control(old,"fill","fake").status_code,422)
        for role in fix.team_access.ALL:
            for method in ("GET","POST"):
                self.assertEqual(fix.team_access.permitted(method,URL,role),role in ("admin","trader"))
        self.assertIn("edge_lifecycle_ack_total", self.c.get("/api/v1/ops/metrics").text)
        from fastapi import FastAPI
        offline = FastAPI()
        offline.include_router(lifecycle_api.router(None,False,"token"))
        with fix.TestClient(offline) as c:
            self.assertEqual(c.get(URL).status_code,403)

    def test_socket_exposes_revision_only(self):
        with self.c.websocket_connect("ws://127.0.0.1:8787/ws/v1/lifecycle",
                                     headers={"origin":"http://127.0.0.1:8787"}) as ws:
            first = ws.receive_json()
            self.assertEqual(set(first), {"revision","heartbeat"})
            self.send(fix.BUY,"buy")
            self.assertGreater(ws.receive_json()["revision"],first["revision"])
