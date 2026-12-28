"""Algorithmic execution invariants, on temporary SQLite or isolated PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
import unittest

from tests.python import test_paper_api as fixture
from edgedesk.trading import slicing
from edgedesk.trading.exchange import Exchange

API = fixture.API + "/algorithms"


class AlgorithmTests(unittest.TestCase):
    post = fixture.PaperTests.post
    depth = fixture.PaperTests.depth

    def setUp(self):
        fixture.PaperTests.setUp(self)
        self.venue = self.client.app.state.exchange
        self.venue.close()
        self.price = self.depth()["anchor"]
        self.cmd = dict(symbol="INFY", side="BUY", qty=8, price=self.price+50,
                        strategy="TWAP", slots=4, interval=2)

    def start(self, key="plan", **kwargs):
        response = self.post("algorithms", self.cmd | kwargs, key)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["receipt"]["order_id"]

    def report(self, symbol="INFY"):
        response = self.client.get(API, params={"symbol":symbol})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["parents"]

    def tick(self, seconds=2):
        self.clock += timedelta(seconds=seconds)
        self.venue.advance()

    def control(self, op, key=None, parent_id=1):
        return self.post("algorithms/control", dict(op=op, parent_id=parent_id), key or op)

    def test_twap_reserves_once_replays_and_settles(self):
        self.assertEqual(self.start(), 1)
        cached = self.client.get(API, params=dict(symbol="INFY", since=1, settings=0)).json()
        self.assertTrue(cached["unchanged"])
        self.assertEqual(self.store.read()["account"]["summary"]["reserved"], 8*self.cmd["price"])
        self.assertEqual(self.post("order", fixture.buy(qty=3)).status_code, 409)
        self.tick(1)
        self.assertEqual(self.report()[0]["timeline"], [])
        self.tick(1)
        self.assertEqual(self.start(), 1)  # same intent, changed liquidity
        self.assertEqual(self.post("algorithms", self.cmd | {"qty":7}, "plan").status_code, 409)
        self.assertEqual(self.report("TCS"), [])
        for _ in range(3):
            self.tick()
        plan, = self.report()
        self.assertEqual((plan["filled"], plan["status"]), (8, "FILLED"))
        self.assertEqual([r["filled"] for r in plan["timeline"]], [2]*4)
        self.assertEqual(plan["shortfall2"], plan["timing2"]+plan["trading2"]+2*plan["fees"])
        self.assertEqual(plan["fees"], sum(plan["components"].values()))
        self.assertEqual(plan["reserved"], 0)
        self.assertEqual(self.store.read()["account"]["summary"]["cash"], 1_500_000-plan["value"])
        self.assertTrue(self.store.reconcile()["ok"])
        check = self.client.get(fixture.API+"/recovery/verify?symbol=INFY").json()
        self.assertTrue(check["ok"], check)
        q = self.client.get(fixture.API+"/execution-quality?symbol=INFY").json()
        self.assertEqual(q["summary"]["filled"], 8)
        self.assertEqual(q["summary"]["fees"], plan["fees"])

    def test_compare_fair_repeatable_read_only(self):
        before = self.store.read()
        request = dict(self.cmd, path="RISE")
        r = self.post("algorithms/benchmark", request)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.post("algorithms/benchmark", request).json(), r.json())
        rows = r.json()["results"]
        self.assertEqual([p["strategy"] for p in rows], ["IMMEDIATE", *slicing.STRATEGIES])
        self.assertEqual({p["mid2"] for p in rows}, {2*self.price})
        self.assertEqual({p["mark"] for p in rows}, {self.price+20})
        for p in rows:
            self.assertLessEqual(p["filled"], 8)
            self.assertEqual(p["shortfall2"], p["execution_cost2"]+p["opportunity2"]+p["fees"]*2)
        zero = self.post("algorithms/benchmark", request | {"price":1}).json()["results"]
        self.assertTrue(all(p["filled"] == 0 and p["shortfall2"] == 320 for p in zero))
        self.assertEqual(before, self.store.read())
        self.assertEqual(self.client.get(fixture.API+"/recovery?symbol=INFY").json()["head"], 0)

    def test_pause_resume_cancel_and_halt_release(self):
        self.start()
        self.tick()
        self.assertEqual(self.control("pause").status_code, 200)
        self.tick(50)
        p, = self.report()
        self.assertTrue(p["paused"])
        self.assertEqual(p["filled"], 2)
        self.assertIsNone(p["shortfall2"])
        self.assertEqual(self.control("resume").status_code, 200)
        self.tick(1)
        self.assertEqual(self.report()[0]["filled"], 2)
        self.tick(1)
        self.assertEqual(self.control("cancel").status_code, 200)
        self.assertTrue(self.control("cancel").json()["replayed"])
        self.assertEqual(self.report()[0]["filled"], 4)
        self.start("next", qty=4)
        self.post("halt", {"enabled":True}, "stop")
        self.tick(10)
        self.assertTrue(all(p["status"] == "CANCELLED" and not p["reserved"] for p in self.report()))
        self.assertTrue(self.store.reconcile()["ok"])

    def test_restart_and_two_dispatchers_cannot_repeat_a_committed_slot(self):
        self.start()
        self.tick()
        self.tick()
        other = Exchange(self.store)
        other.stop.set()
        other.start()
        self.addCleanup(other.close)
        other.advance()
        self.assertEqual(len(self.report()[0]["timeline"]), 2)
        self.clock += timedelta(minutes=10)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda venue:venue.advance(), (self.venue, other)))
        self.assertEqual(self.report()[0]["filled"], 6)
        self.clock += timedelta(seconds=2)
        other.advance()
        plan, = self.report()
        self.assertEqual([r["order_id"] for r in plan["timeline"]], [2,3,4,5])
        self.assertEqual(plan["filled"], 8)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_rollback_retry_and_emergency_risk(self):
        self.start()
        with patch.object(self.store.depth, "record_account", side_effect=RuntimeError("interrupt")):
            with self.assertRaises(RuntimeError):
                self.tick()
        self.assertEqual(self.report()[0]["index"], 0)
        self.tick(0)
        self.assertEqual(self.report()[0]["filled"], 2)
        limits = self.store.read()["account"]["limits"] | {"max_order":self.price*3}
        self.post("limits", limits, "limit")
        self.assertEqual(self.report()[0]["status"], "CANCELLED")
        self.assertEqual(self.post("algorithms", self.cmd, "larger").status_code, 409)
        self.assertEqual(self.store.read()["account"]["summary"]["reserved"], 0)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_sell_reserves_inventory_without_double_counting(self):
        self.assertEqual(self.post("order", fixture.buy(qty=8)).status_code, 200)
        self.start(side="SELL", price=self.price-50, strategy="ICEBERG", clip=2)
        self.assertEqual(self.store.read()["account"]["positions"][0]["available"], 0)
        self.assertEqual(self.post("order", fixture.buy(side="SELL"), "extra").status_code, 409)
        for _ in range(4):
            self.tick()
        p, = self.report()
        self.assertEqual(p["filled"], 8)
        self.assertEqual(p["execution_cost2"], p["mid2"]*8-2*p["value"])
        self.assertFalse(self.store.read()["account"]["positions"])
        self.assertTrue(self.store.reconcile()["ok"])

    def test_customer_volume_is_excluded_and_expiry_keeps_remainder(self):
        self.start(strategy="POV", participation=10)
        self.assertEqual(self.post("exchange", fixture.buy(qty=2, tif="IOC")).status_code, 200)
        for _ in range(4):
            self.tick()
        p, = self.report()
        self.assertEqual([r["volume"] for r in p["timeline"]], [8,11,21,26])
        self.assertEqual([r["cumulative"] for r in p["timeline"]], [0,1,2,2])
        self.assertEqual(p["status"], "CANCELLED")
        self.assertEqual(p["remaining"], 6)
        self.assertEqual(p["reserved"], 0)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_unmarketable_retries_only_charge_missed_shares_once(self):
        self.start(price=self.price-100)
        self.post("tick", dict(symbol="INFY", price=self.price+100, volume=100), "new-price")
        for _ in range(4):
            self.tick()
        p, = self.report()
        self.assertEqual(p["filled"], 0)
        self.assertEqual(p["opportunity2"], 2*100*8)
        self.assertEqual(p["shortfall2"], p["opportunity2"])
        self.assertIsNone(p["slippage_bps"])
        self.assertEqual(p["reserved"], 0)

    def test_validation_and_frozen_flow_profile(self):
        for i, change in enumerate([dict(qty=True),dict(slots=61),dict(interval=0),dict(price=0),
                                    dict(symbol="BAD"),dict(parent_id=1),dict(strategy="UNKNOWN")]):
            self.assertEqual(self.post("algorithms", self.cmd | change, str(i)).status_code, 422)
        self.assertEqual(self.post("algorithms", self.cmd | dict(strategy="ICEBERG",clip=1)).status_code, 409)
        self.venue.watch("INFY", 1)
        for _ in range(4):
            self.tick()
        self.start(strategy="VWAP")
        for _ in range(4):
            self.tick()
        p, = self.report()
        self.assertEqual(p["weights"], [8,3,10,5])
        self.assertEqual([r["target"] for r in p["timeline"]], [2,3,6,8])
        self.assertEqual(p["filled"], 8)
        self.assertTrue(self.store.reconcile()["ok"])
