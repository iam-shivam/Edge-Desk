"""Shared SQLite and PostgreSQL recovery, isolation and evidence checks."""
from unittest.mock import patch
import unittest

from tests.python import test_paper_api as fixture
from edgedesk.trading.exchange import Exchange
from edgedesk.trading.exchange_journal import INTERVAL
from edgedesk.trading.paper_store import transaction

API = fixture.API
buy = fixture.buy


class ExchangeRecoveryTests(unittest.TestCase):
    setUp = fixture.PaperTests.setUp
    post = fixture.PaperTests.post
    depth = fixture.PaperTests.depth

    def manual(self):
        venue = self.client.app.state.exchange
        venue.close()
        venue.watch("INFY", 1)
        return venue

    def history(self, **params):
        response = self.client.get(API+"/recovery", params={"symbol":"INFY", **params})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def verify(self):
        return self.client.get(API+"/recovery/verify?symbol=INFY")

    def quality(self, side="BUY"):
        r = self.client.get(API+"/execution-quality", params={"symbol":"INFY","side":side})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_exact_restart_snapshot_tail_step_and_read_only_replay(self):
        venue = self.manual()
        self.assertEqual(self.history()["head"], 0)
        seen = []
        for _ in range(INTERVAL+3):
            venue.advance()
            seen.append(venue.frames["INFY"])
        self.assertEqual(self.store.read()["revision"], 0)
        result = self.history(at=INTERVAL, count=12)
        self.assertEqual(result["stats"]["checkpoint"], INTERVAL)
        self.assertEqual(result["stats"]["replayed"], 3)
        self.assertEqual(result["snapshot_count"], 2)
        for frame, live in zip(result["frames"], seen[-4:], strict=True):
            for k in ("bids", "asks", "tape"):
                self.assertEqual(frame[k], live[k])
        self.assertEqual(self.history(symbol="TCS")["head"], 0)
        before = self.store.read()
        self.store.start()
        restarted = Exchange(self.store)
        restarted.stop.set()
        restarted.start()
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.recovered["INFY"]["replayed"], 3)
        self.assertEqual(restarted.snapshot("INFY")["tape"], seen[-1]["tape"])
        restarted.watch("INFY", 1)
        restarted.advance()
        self.assertEqual(restarted.frames["INFY"]["cursor"], INTERVAL+4)
        self.assertEqual(self.store.read(), before)
        self.assertTrue(self.verify().json()["ok"])

    def test_fill_cancel_fees_quality_and_retry_link(self):
        venue = self.manual()
        mark = self.depth()["anchor"]
        ticket = buy(kind="LIMIT", price=mark, qty=4, tif="GTC")
        self.assertEqual(self.post("exchange", ticket).status_code, 200)
        venue.advance()
        venue.advance()
        self.assertEqual(self.depth()["active"][0]["filled"], 3)
        self.assertIsNone(self.quality()["summary"]["shortfall2"])
        self.post("cancel", {"order_id":1}, "withdraw")
        self.assertEqual(self.history()["frames"][0]["kind"], "CANCEL")
        self.assertFalse(self.history()["frames"][0]["orders"])
        self.assertEqual(self.history(at=1)["frames"][0]["orders"][0]["qty"], 4)
        self.assertTrue(self.post("exchange",ticket).json()["replayed"])
        self.assertEqual(self.history()["head"], 4)
        order = self.quality()["rows"][0]
        self.assertEqual((order["filled"], order["fill_pct"], order["mark"]), (3,75,mark))
        self.assertEqual(order["execution_cost2"], 0)
        self.assertEqual(order["fees"]*2, order["shortfall2"])
        self.assertGreater(order["fees"], 0)
        self.assertEqual(self.quality("SELL")["summary"]["orders"], 0)
        audit = self.verify().json()
        self.assertTrue(audit["ok"], audit)
        self.assertEqual(audit["fills"], 1)
        self.assertEqual(self.store.read()["revision"], 3)

    def test_multiple_prices_link_to_reconciliation_and_isolate_legacy_ticket(self):
        self.manual()
        self.post("order",buy(), "legacy")
        self.post("exchange",buy(qty=8,tif="FOK"))
        self.post("exchange",buy(qty=4,tif="IOC",side="SELL"), "sell")
        self.post("exchange",buy(qty=10000,tif="FOK"), "risk")
        before = self.store.read()
        report = self.quality()
        self.assertEqual(report["summary"]["orders"], 1)
        self.assertEqual(report["rejected"], 1)
        self.assertEqual(report["rows"][0]["id"], 2)
        self.assertGreater(report["summary"]["slippage_bps"], 0)
        self.assertGreater(self.quality("SELL")["summary"]["slippage_bps"], 0)
        self.assertGreater(len(report["rows"][0]["fills"]), 1)
        self.assertTrue(self.verify().json()["ok"])
        self.assertEqual(self.store.read(), before)

    def test_after_append_rollback_and_different_retry_market(self):
        venue = self.manual()
        venue.advance()
        original = self.store.depth.append

        def interrupt(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("fail before commit")

        with patch.object(self.store.depth, "append", interrupt), self.assertRaises(RuntimeError):
            venue.submit("lost", buy(tif="IOC"))
        self.assertEqual(self.history()["head"],1)
        self.assertEqual(self.store.read()["revision"],0)
        venue.advance()
        self.assertTrue(venue.submit("lost",buy(tif="IOC"))["accepted"])
        self.assertEqual(self.history()["head"],3)
        self.assertTrue(self.verify().json()["ok"])

    def test_damaged_checkpoint_falls_back_and_event_gap_blocks_matching(self):
        venue = self.manual()
        for _ in range(4):
            venue.advance()
        journal = self.store.depth
        s,e = journal.snapshots,journal.events
        with transaction(self.engine) as db:
            db.execute(s.update().where(s.c.symbol=="INFY").values(state={}))
        result = self.history()
        self.assertTrue(result["stats"]["warnings"])
        self.assertEqual(result["stats"]["replayed"], 4)
        self.assertEqual(result["frames"][0]["bids"], venue.frames["INFY"]["bids"])
        self.assertFalse(self.verify().json()["ok"])
        with transaction(self.engine) as db:
            db.execute(e.delete().where(e.c.symbol=="INFY",e.c.seq==3))
        self.assertEqual(self.verify().status_code,409)
        venue.start()
        self.assertIn("INFY",venue.blocked)
        self.assertEqual(self.post("exchange",buy(tif="IOC")).status_code,409)
        self.assertEqual(self.store.read()["revision"],0)
        self.assertEqual(self.post("exchange",buy("SBIN",tif="IOC"), "safe").status_code,200)

    def test_validation_drill_guard_and_tick_recentre(self):
        v = self.manual()
        v.advance()
        before = self.store.read()
        for query in ("symbol=UNKNOWN","symbol=INFY&at=2","symbol=INFY&count=100"):
            self.assertEqual(self.client.get(API+"/recovery?"+query).status_code,422)
        self.assertEqual(self.client.post(API+"/recovery/drill",json={}).status_code,403)
        self.assertEqual(self.post("recovery/drill",{"path":"reject"}).status_code,422)
        self.assertEqual(self.store.read(), before)
        self.post("tick",dict(symbol="INFY",price=12345,volume=4))
        frame = self.history()["frames"][0]
        self.assertEqual(frame["anchor"],12345)
        self.assertEqual(frame["tape"],[])
        self.assertTrue(self.verify().json()["ok"])
