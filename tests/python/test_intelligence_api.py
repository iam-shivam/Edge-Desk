"""HTTP, recovery and SQL isolation checks shared by SQLite and PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import time
import unittest

from tests.python import test_paper_api as fixture
from edgedesk.trading import impact_lab
from edgedesk.trading.paper_store import Conflict, transaction

API = fixture.API


class IntelligenceTests(unittest.TestCase):
    post = fixture.PaperTests.post

    def setUp(self):
        fixture.PaperTests.setUp(self)
        self.service = self.client.app.state.intelligence
        self.client.app.state.exchange.close()
        self.hub = self.service.hub
        self.price = self.hub.snapshot("INFY")["anchor"]
        self.cmd = dict(symbol="INFY", qty=6, side="BUY", price=self.price+50, policy="LIQUIDITY")
        self.study = dict(self.cmd, scenario="THIN", seed=19, trials=10, slots=3)

    def test_automatic_study_reproduces_without_orders(self):
        before = self.store.read()
        r = self.post("liquidity", self.study)
        self.assertEqual(r.status_code, 202, r.text)
        job = r.json()["id"]
        for _ in range(150):
            data = self.client.get(API+"/liquidity?symbol=INFY&run="+job).json()["run"]
            if data["status"] == "done":
                break
            time.sleep(.1)
        self.assertEqual(data["status"], "done")
        self.assertEqual(data["result"], impact_lab.simulate(data["source"], data["config"]))
        self.assertEqual(self.store.read(), before)
        self.assertTrue(self.post("liquidity", self.study).json()["replayed"])
        self.assertEqual(self.post("liquidity", dict(self.study, seed=2)).status_code, 409)
        self.assertEqual(self.post("liquidity", dict(self.study, trials=999)).status_code, 422)
        self.assertEqual(self.post("liquidity", dict(self.study, venues=[])).status_code, 422)
        self.assertEqual(self.client.get(API+"/liquidity?symbol=RELIANCE&run="+job).status_code, 404)

    def test_lease_recovery_queue_and_stale_fencing(self):
        self.service.close()
        for i in range(4):
            self.assertEqual(self.post("liquidity", self.study, str(i)).status_code, 202)
        self.assertEqual(self.post("liquidity", self.study, "overflow").status_code, 409)
        first = self.service.claim()
        t = self.service.runs
        with transaction(self.engine) as db:
            db.execute(t.update().where(t.c.id == first["id"]).values(lease=0))
        self.assertTrue(self.service.work())
        after = self.service.history("INFY", first["id"])["run"]
        self.assertEqual((after["status"], after["attempts"]), ("done", 2))

    def test_replay_preserves_impact_and_refill(self):
        self.hub.watch("INFY", 1)
        quote = self.post("routing/preview", self.cmd).json()
        self.assertEqual(quote["estimate"]["fill_pct"], 100)
        self.assertGreater(quote["estimate"]["shift_paise"], 0)
        self.assertEqual(self.post("routing", self.cmd).status_code, 200)
        self.clock += timedelta(seconds=1)
        self.hub.pump(False)
        f = self.hub.snapshot("INFY")
        self.assertEqual(sum(v["impact"].get("BUY",0) for v in f["venues"]), 6)
        self.hub.pump()
        after = self.hub.snapshot("INFY")
        self.assertTrue(any(v["impact"]["asks"] for v in after["venues"]))
        for v in after["venues"]:
            url = API+"/routing/replay?symbol=INFY&venue_id="+v["venue"]
            self.assertEqual(self.client.get(url).json()["frames"][0]["impact"], v["impact"])
            self.assertEqual(v["impact"]["slow"], 6)
        for _ in range(8):
            self.hub.pump()
        self.assertTrue(all(not any(v["impact"].values()) for v in self.hub.snapshot("INFY")["venues"]))
        self.assertTrue(self.client.get(API+"/routing/verify?symbol=INFY").json()["ok"])
        self.assertTrue(self.store.reconcile()["ok"])

    def create_burst(self):
        for i in range(5):
            r = self.post("order", fixture.buy(qty=999999), "rejected"+str(i))
            self.assertEqual(r.status_code, 409, r.text)

    def test_automatic_signal_immutable_evidence_and_review(self):
        self.create_burst()
        for _ in range(100):
            inbox = self.client.get(API+"/surveillance").json()
            if inbox["through"] == 5:
                break
            time.sleep(.1)
        self.assertEqual(inbox["through"], 5, inbox)
        case, = inbox["items"]
        self.assertEqual(case["rule"], "REJECTIONS")
        cmd = dict(case_id=case["id"], version=0, status="REVIEW", note="Reviewing size limits")
        path = "surveillance/review"
        self.assertEqual(self.post(path, dict(cmd, status="CLOSED")).status_code, 409)
        self.assertEqual(self.post(path, dict(cmd, actor="x")).status_code, 422)
        self.assertEqual(self.post(path, cmd).status_code, 200)
        self.assertTrue(self.post(path, cmd).json()["replayed"])
        self.assertEqual(self.post(path, cmd, "stale").status_code, 409)
        self.assertEqual(self.post(path, dict(cmd, version=1, status="DISMISSED",
                                             note="Training drill verified"), "ok").status_code, 200)
        self.post("order", fixture.buy(qty=999999), "another")
        self.service.scan()
        after, = self.service.inbox("DISMISSED")["items"]
        self.assertEqual(after["evidence"], case["evidence"])
        self.assertEqual([a["actor"] for a in after["history"]], ["personal"]*2)
        self.assertEqual(self.service.inbox("OPEN")["items"], [])
        self.assertEqual(self.store.read()["revision"], 6)

    def test_concurrent_reviews(self):
        self.create_burst()
        self.service.scan()
        case, = self.service.inbox()["items"]
        def change(who):
            try:
                self.service.review(dict(case_id=case["id"], version=0, status="REVIEW",
                                         note="Checking order"), who, who)
                return True
            except Conflict:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(change, ["risk1", "risk2"])), 1)
        self.assertEqual(len(self.service.inbox()["items"][0]["history"]), 1)

    def test_manual_withdrawals_and_blocked_self_match(self):
        self.assertEqual(self.post("order", fixture.buy(), "inventory").status_code, 200)
        keys = []
        for i in range(4):
            body = fixture.buy(kind="LIMIT", price=self.price-1-i, tif="GTC")
            r = self.post("exchange", body, "entry"+str(i))
            self.assertEqual(r.status_code, 200, r.text)
            keys.append(r.json()["receipt"]["order_id"])
        sell = fixture.buy(side="SELL", kind="LIMIT", price=self.price-1, tif="IOC")
        self.assertEqual(self.post("exchange", sell, "cross").status_code, 409)
        for k in keys:
            self.assertEqual(self.post("cancel", dict(order_id=k), "cancel"+str(k)).status_code, 200)
        self.service.scan()
        self.assertEqual({c["rule"] for c in self.service.inbox()["items"]},
                         {"CANCEL", "LAYERING", "SELF_CROSS"})
