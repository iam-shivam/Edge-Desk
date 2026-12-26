"""Price-time invariants independent of FastAPI and the database."""
import random
import unittest

from edgedesk.trading import oms_core
from edgedesk.trading.matching import OrderBook


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.book = OrderBook(10_000)

    def test_best_price_then_fifo_and_partial_head(self):
        book = self.book
        book.submit("SELL", 40, 10_100, "GTC")
        first, *_ = book.submit("SELL", 30, 10_000, "GTC")
        second, *_ = book.submit("SELL", 50, 10_000, "GTC")
        _, left, fills = book.submit("BUY", 50, 10_000, "GTC", 1)
        self.assertEqual(left, 0)
        self.assertEqual([(f["maker"], f["qty"]) for f in fills], [(first, 30), (second, 20)])
        _, _, fills = book.submit("BUY", 50, 10_100, "FOK", 2)
        self.assertEqual([(f["price"], f["qty"]) for f in fills], [(10000, 30), (10100, 20)])
        self.assertEqual(book.depth("SELL"), [dict(price=10100, orders=1, qty=20, own=0)])

    def test_ioc_never_rests_and_fok_is_atomic(self):
        b = self.book
        b.submit("BUY", 10, 9900, "GTC")
        b.submit("BUY", 5, 9901, "GTC")
        before = b.external()
        with self.assertRaisesRegex(ValueError, "fill or kill"):
            b.submit("SELL", 6, 9901, "FOK", 1)
        self.assertEqual(before, b.external())
        _, left, fills = b.submit("SELL", 6, 9901, "IOC", 1)
        self.assertEqual((left, fills[0]["price"]), (1, 9901))
        self.assertFalse(b.depth("SELL"))
        self.assertEqual(b.depth("BUY")[0]["qty"], 10)

    def test_restore_mixed_queue_and_no_self_trade(self):
        book = self.book
        book.submit("BUY", 2, 9999, "GTC")
        priority, *_ = book.submit("BUY", 7, 9999, "GTC", 3)
        book.submit("BUY", 2, 9999, "GTC")
        restored = OrderBook.restore(book.external(), [dict(priority=priority, side="BUY",
                                     price=9999, qty=7, filled=0, id=3)])
        with self.assertRaisesRegex(ValueError, "own order"):
            restored.submit("SELL", 3, order_id=4)
        self.assertEqual(restored.depth("BUY"), book.depth("BUY"))
        _, _, trades = restored.submit("SELL", 5)
        self.assertEqual([(t["order_id"], t["qty"]) for t in trades], [(None, 2), (3, 3)])
        self.assertEqual(restored.depth("BUY")[0]["own"], 4)

    def test_input_bounds(self):
        for args in [("BUY", True), ("BUY", 0), ("SELL", -2), ("B", 2),
                     ("SELL", 3, 1.1), ("SELL", 2, None, "GTC"), ("BUY", 3, 55, "DAY")]:
            with self.assertRaises(ValueError):
                self.book.submit(*args)

    def test_one_paise_risk_breach_rolls_back_earlier_levels(self):
        at = "2026-12-24T10:00:00+05:30"
        s = oms_core.new_account()
        oms_core.apply(s, dict(action="tick", symbol="INFY", price=10000, volume=1), at)
        self.book.submit("SELL", 1, 10000, "GTC")
        self.book.submit("SELL", 1, 10001, "GTC")
        s["limits"]["max_order"] = 20_000
        proposal = dict(action="exchange", symbol="INFY", kind="MARKET", side="BUY",
                        qty=2, tif="FOK", market=self.book.external())
        before = oms_core.view(s)
        with self.assertRaisesRegex(ValueError, "per-order limit"):
            oms_core.apply(s, proposal, at)
        self.assertEqual(before, oms_core.view(s))
        self.assertNotIn("depth", s)
        s["limits"].update(max_order=20_001, daily_loss=1)
        oms_core.apply(s, proposal, at)
        self.assertTrue(s["loss_locked"])
        self.assertEqual(oms_core.view(s)["summary"]["day_pnl"], -1)

    def test_refresh_cannot_jump_in_front_of_a_resting_customer(self):
        b = self.book
        b.replenish(0)
        b.submit("BUY", 4, 9980, "GTC", 1)
        b.replenish(1)
        self.assertEqual(b.levels["BUY"][9980][0].order_id, 1)
        for step in range(2, 150):
            b.replenish(step)
            self.assertLessEqual(len(b.external()["lots"]), 40)
        self.assertEqual(b.levels["BUY"][9980][0].qty, 4)

    def test_random_stream_conserves_quantity_and_never_crosses(self):
        rng = random.Random(735)
        b = self.book
        outstanding = 0
        for _ in range(500):
            side = rng.choice(["BUY", "SELL"])
            qty = rng.randint(1, 90)
            price = rng.randint(9995, 10005)
            _, _, fills = b.submit(side, qty, price, "GTC")
            outstanding += qty - 2 * sum(f["qty"] for f in fills)
            bids, asks = b.depth("BUY", 100), b.depth("SELL", 100)
            self.assertEqual(outstanding, sum(l["qty"] for l in bids + asks))
            if bids and asks:
                self.assertLess(bids[0]["price"], asks[0]["price"])
            for fill in fills:
                self.assertTrue(fill["price"] <= price if side == "BUY" else fill["price"] >= price)
            self.assertEqual(OrderBook.restore(b.external(), []).depth(side), b.depth(side))
