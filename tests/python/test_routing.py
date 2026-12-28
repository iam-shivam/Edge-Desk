"""SQL-backed paper routing, isolated time, recovery and venue-level proof."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
import unittest

from tests.python import test_paper_api as fixture
from edgedesk.trading.exchange import Exchange
from edgedesk.trading import routing
from edgedesk.trading.paper_store import transaction

API = fixture.API+"/routing"


class RoutingTests(unittest.TestCase):
    post = fixture.PaperTests.post

    def setUp(self):
        fixture.PaperTests.setUp(self)
        self.exchange = self.client.app.state.exchange
        self.exchange.close()
        self.hub = self.exchange.hub
        self.anchor = self.frame()["anchor"]
        self.cmd = dict(symbol="INFY", qty=9, side="BUY", price=self.anchor+50, policy="COST")

    def frame(self, symbol="INFY"):
        result = self.client.get(API, params={"symbol":symbol})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["frame"]

    def start(self, key="start", **changes):
        result = self.post("routing", self.cmd | changes, key)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["frame"]["routes"][0]

    def mode(self, venue, mode):
        r = self.post("routing/mode", dict(symbol="INFY", venue_id=venue, mode=mode), venue+mode)
        self.assertEqual(r.status_code, 200, r.text)

    def tick(self, ms=1000, refresh=False):
        self.clock += timedelta(milliseconds=ms)
        self.hub.pump(refresh)

    def test_split_limits_latency_and_reconciliation(self):
        original = self.store.read()
        preview = self.post("routing/preview", self.cmd).json()
        self.assertTrue(preview["accepted"], preview)
        self.assertGreater(len(preview["legs"]), 1)
        self.assertEqual(self.store.read(), original)
        p = self.start()
        self.assertEqual(p["reserved"], self.cmd["price"]*9)
        self.assertEqual(sum(l["qty"] for l in p["legs"]), 9)
        self.assertEqual(self.post("order", fixture.buy(qty=2)).status_code, 409)
        self.tick(180)
        partial, = self.frame()["routes"]
        self.assertTrue(0 < partial["filled"] < 9, partial)
        self.tick()
        done, = self.frame()["routes"]
        self.assertEqual((done["status"],done["filled"],done["reserved"]), ("FILLED",9,0))
        self.assertEqual(done["value"], preview["gross"])
        self.assertEqual(self.frame("TCS")["routes"], [])
        self.assertTrue(self.store.reconcile()["ok"])
        self.assertEqual(self.store.read()["account"]["summary"]["cash"], 1_500_000-done["value"])
        self.assertTrue(self.post("routing", self.cmd, "start").json()["replayed"])
        self.assertEqual(self.post("routing", dict(self.cmd,qty=8), "start").status_code,409)
        self.assertTrue(self.client.get(API+"/verify?symbol=INFY").json()["ok"])
        self.assertTrue(self.client.get(fixture.API+"/recovery/verify?symbol=INFY").json()["ok"])
        q = self.client.get(fixture.API+"/execution-quality?symbol=INFY").json()
        self.assertEqual(q["summary"]["filled"],9)
        self.assertTrue(all(r["venue_id"] for r in q["rows"]))

    def test_outage_after_plan_and_fallback(self):
        p = self.start(qty=3,policy="SPEED")
        self.assertEqual(p["legs"][0]["venue"],"A")
        self.mode("A","OFFLINE")
        self.tick()
        pending = self.frame()["routes"][0]
        self.assertEqual(pending["legs"][0]["state"],"SKIPPED")
        self.assertEqual(len(pending["decisions"]),2)
        self.tick()
        final, = self.frame()["routes"]
        self.assertEqual(final["filled"],3)
        self.assertEqual(self.store.read()["account"]["summary"]["reserved"],0)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_ack_loss_recovery_and_competing_workers(self):
        self.mode("A","ACK_LOSS")
        self.start(qty=2,policy="SPEED")
        self.tick()
        p = self.frame()["routes"][0]
        self.assertEqual(p["legs"][0]["state"],"UNCONFIRMED")
        before = self.store.read()["account"]["journal"]
        other = Exchange(self.store)
        other.stop.set()
        other.start()
        self.addCleanup(other.close)
        self.clock += timedelta(seconds=4)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda h:h.pump(False), (self.hub, other.hub)))
        p = self.frame()["routes"][0]
        self.assertEqual(p["legs"][0]["state"],"RECOVERED")
        self.assertEqual(p["filled"],2)
        self.assertEqual(self.store.read()["account"]["journal"],before)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_separate_tapes_restore_mark_and_exclude_stale_quotes(self):
        self.hub.watch("INFY",1)
        self.tick(refresh=True)
        self.mode("B","STALE")
        old = self.frame()["venues"][1]["seq"]
        self.tick(refresh=True)
        f = self.frame()
        self.assertEqual(f["venues"][1]["seq"],old)
        self.assertTrue(all("B" not in l["venues"] for l in f["book"]["bids"]+f["book"]["asks"]))
        before = self.store.read()
        for v in f["venues"]:
            r = self.client.get(API+"/replay",params=dict(symbol="INFY",venue_id=v["venue"]))
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()["frames"][0]["bids"],v["bids"])
        self.assertEqual(before,self.store.read())
        self.clock += timedelta(seconds=6)
        self.assertFalse(self.frame()["book"]["asks"])
        self.assertEqual(self.post("routing",self.cmd).status_code,409)
        self.tick(refresh=True)
        self.assertEqual(self.post("tick",dict(symbol="INFY",price=self.anchor+20,volume=12),"tick").status_code,200)
        self.assertEqual(self.frame()["anchor"],self.anchor+20)
        self.assertTrue(self.client.get(API+"/verify?symbol=INFY").json()["ok"])

    def test_sell_reserves_stock_and_halt_releases_pending(self):
        self.assertEqual(self.post("order",fixture.buy(qty=9)).status_code,200)
        p = self.start(side="SELL",price=self.anchor-50)
        self.assertEqual(self.frame()["shares"],0)
        self.tick(200)
        self.assertEqual(self.post("halt",dict(enabled=True),"halt").status_code,200)
        self.tick()
        final = self.frame()["routes"][0]
        self.assertEqual(final["status"],"CANCELLED")
        self.assertGreater(final["filled"],0)
        self.assertEqual(self.frame()["shares"],p["qty"]-final["filled"])
        self.assertTrue(self.store.reconcile()["ok"])

    def test_rollback_and_idempotent_dispatch(self):
        self.start(qty=2,policy="SPEED")
        with patch.object(self.store.depth,"record_account",side_effect=RuntimeError("fault")):
            with self.assertRaises(RuntimeError):
                self.tick()
        self.assertEqual(self.frame()["routes"][0]["filled"],0)
        self.tick(0)
        self.tick(0)
        self.assertEqual(self.frame()["routes"][0]["filled"],2)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_limit_partial_no_extra_debit_and_cancel(self):
        p = self.start(price=self.anchor+3)
        self.assertGreater(p["decisions"][0]["remainder"],0)
        self.tick()
        self.tick()
        p = self.frame()["routes"][0]
        self.assertTrue(0 < p["filled"] < 9)
        self.assertEqual((p["reserved"],p["status"]),(0,"CANCELLED"))
        p = self.start(key="second",qty=2)
        self.post("cancel",dict(order_id=p["id"]),"cancel")
        self.tick()
        self.assertEqual(self.frame()["routes"][0]["filled"],0)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_reject_bad_client_inputs_and_tampered_ack(self):
        for i,fields in enumerate([dict(venue_id="A"),dict(qty=True),dict(price=0),dict(symbol="@B:INFY"),
                                   dict(decision={}),dict(policy="FASTEST")]):
            self.assertEqual(self.post("routing",self.cmd | fields,str(i)).status_code,422)
        self.mode("A","ACK_LOSS")
        self.start(qty=2,policy="SPEED")
        self.tick()
        journal = self.store.depth
        with transaction(self.store.engine) as db:
            e = journal.events
            db.execute(e.update().where(journal.scope(e,"@A:INFY"),e.c.kind=="ORDER").values(body={}))
        before = self.store.read()
        self.tick(4000)
        self.assertIn("INFY",self.hub.blocked)
        self.assertEqual(before,self.store.read())

    def test_socket_is_read_only(self):
        self.exchange.stop.clear()  # The manual clock setup joined the worker above.
        with self.client.websocket_connect("ws://127.0.0.1:8787/ws/v1/routing?symbol=INFY",
                headers={"origin":"http://127.0.0.1:8787"}) as ws:
            self.assertEqual(len(ws.receive_json()["venues"]),3)
        self.assertEqual(self.store.read()["revision"],0)

    def test_failover_waits_for_missing_ack_before_reallocating(self):
        self.mode("A","ACK_LOSS")
        self.start()
        self.mode("B","OFFLINE")
        self.tick()
        p, = self.frame()["routes"]
        self.assertTrue(any(l["state"]=="UNCONFIRMED" for l in p["legs"]))
        self.assertEqual(len(p["decisions"]),1)
        self.mode("A","OPEN")
        self.tick(2000)
        self.assertEqual(len(self.frame()["routes"][0]["decisions"]),1)
        self.tick()
        p, = self.frame()["routes"]
        self.assertEqual(len(p["decisions"]),2)
        self.assertEqual(p["decisions"][1]["routed"],9-p["filled"])
        self.tick()
        p, = self.frame()["routes"]
        self.assertEqual(p["filled"],9)
        self.assertEqual(sum(l["filled"] for l in p["legs"]),9)
        self.assertTrue(self.store.reconcile()["ok"])
