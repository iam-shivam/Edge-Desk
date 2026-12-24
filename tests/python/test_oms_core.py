"""Offline acceptance tests for the pure paper account state machine."""
import json
import random
import unittest

from edgedesk.trading.oms_core import DEFAULT_LIMITS, apply, new_account, roll_day, view


NOW = "2026-12-23T13:30:00+05:30"


class PaperAccount(unittest.TestCase):
    def setUp(self):
        self.account = new_account(1_500_000)  # 15,000 INR
        self.now = NOW
        self.tick(100_000)

    def act(self, action, **fields):
        result = apply(self.account, dict(action=action, **fields), self.now)
        self.assertTrue(view(self.account)["integrity"]["ok"])
        return result

    def tick(self, price, volume=100, symbol="INFY"):
        return self.act("tick", price=price, symbol=symbol, volume=volume)

    def order(self, qty, side="BUY", kind="MARKET", price=None, symbol="INFY"):
        return self.act("order", qty=qty, symbol=symbol, side=side, kind=kind, price=price)

    def limits(self, **kwargs):
        self.act("limits", **dict(DEFAULT_LIMITS, **kwargs))

    def test_shared_cash_and_cancel(self):
        self.tick(110_000, symbol="TCS")
        self.tick(110_000)
        first = self.order(10, kind="LIMIT", price=100_000)
        self.assertEqual(first["order_id"], 1)
        account = view(self.account)
        self.assertEqual(account["summary"]["available"], 500_000)
        self.assertEqual(account["summary"]["reserved"], 1_000_000)
        self.assertEqual(account["summary"]["equity"], 1_500_000)
        before = json.dumps(self.account)
        with self.assertRaisesRegex(ValueError, "cash"):
            self.order(10, kind="LIMIT", price=100_000, symbol="TCS")
        self.assertEqual(before, json.dumps(self.account))
        self.act("cancel", order_id=1)
        self.assertEqual(view(self.account)["summary"]["available"], 1_500_000)
        self.assertEqual(view(self.account)["orders"][0]["status"], "CANCELLED")
        with self.assertRaises(ValueError):
            self.act("cancel", order_id=1)

    def test_fifo_partial_and_improvement(self):
        self.order(4, kind="LIMIT", price=95_000)
        self.order(3, kind="LIMIT", price=99_000)
        self.tick(94_000, 5)
        v = view(self.account)
        last, first = v["orders"]
        self.assertEqual((first["filled"], last["filled"]), (4, 1))
        self.assertEqual(last["status"], "PARTIAL")
        self.assertEqual(v["summary"]["reserved"], 198_000)
        self.assertEqual(v["summary"]["available"], 1_500_000 - 470_000 - 198_000)
        self.assertEqual(v["quotes"]["INFY"]["volume"], 0)
        self.act("cancel", order_id=2)
        self.assertEqual(view(self.account)["summary"]["cash"], 1_030_000)
        self.assertEqual(view(self.account)["summary"]["reserved"], 0)

    def test_stop_trigger_sticky_and_gap_charged(self):
        self.order(4, kind="STOP", price=110_000)
        self.tick(109_900, 12)
        self.assertFalse(view(self.account)["orders"][0]["triggered"])
        self.tick(120_000, 2)
        self.assertTrue(view(self.account)["orders"][0]["triggered"])
        self.tick(100_000, 2)
        result = view(self.account)
        self.assertEqual(result["orders"][0]["avg_price"], 110_000)
        self.assertEqual(result["orders"][0]["status"], "FILLED")
        self.assertEqual(result["summary"]["cash"], 1_060_000)
        self.assertEqual(result["summary"]["unrealized"], -40_000)

    def test_gap_beyond_cash_cancels_without_spending(self):
        self.order(10, kind="STOP", price=120_000)
        self.tick(151_000)
        v = view(self.account)
        self.assertEqual(v["orders"][0]["status"], "CANCELLED")
        self.assertIn("cash", v["orders"][0]["reason"])
        self.assertEqual(v["summary"]["available"], 1_500_000)
        self.assertEqual(v["positions"], [])

    def test_limited_liquidity_reprices_future_market_fills(self):
        self.tick(100_000, 1)
        self.order(3)
        self.tick(105_000, 1)
        self.tick(110_000, 1)
        v = view(self.account)
        self.assertEqual(v["orders"][0]["avg_price"], 105_000)
        self.assertEqual(v["summary"]["unrealized"], 15_000)
        self.assertEqual(v["summary"]["cash"], 1_185_000)

    def test_sell_reservation_and_short_prevention(self):
        self.order(6)
        self.order(4, "SELL", "LIMIT", 125_000)
        self.assertEqual(view(self.account)["positions"][0]["available"], 2)
        with self.assertRaisesRegex(ValueError, "shares"):
            self.order(3, "SELL")
        self.tick(130_000, 3)
        self.assertEqual(view(self.account)["positions"][0]["reserved"], 1)
        self.act("cancel", order_id=2)
        self.order(3, "SELL", "STOP", 90_000)
        self.tick(80_000)
        v = view(self.account)
        self.assertEqual(v["positions"], [])
        self.assertEqual(v["summary"]["realized"], 30_000)
        self.assertEqual(v["summary"]["cash"], 1_530_000)
        self.assertEqual(v["summary"]["cost"], 0)

    def test_fractional_paise_distribution_conserves_cost(self):
        self.tick(101)
        self.order(1)
        self.tick(102)
        self.order(2)
        self.tick(100)
        for _ in range(3):
            self.order(1, "SELL")
        result = view(self.account)
        self.assertEqual(result["summary"]["realized"], -5)
        self.assertEqual(result["summary"]["cost"], 0)
        self.assertEqual(result["summary"]["equity"], 1_499_995)

    def test_order_symbol_and_portfolio_limits(self):
        self.limits(max_order=300_000, max_symbol=400_000, max_gross=500_000)
        self.tick(100_000, symbol="TCS")
        with self.assertRaisesRegex(ValueError, "per-order"):
            self.order(4)
        self.order(2)
        self.order(2, kind="LIMIT", price=90_000)
        with self.assertRaisesRegex(ValueError, "Symbol"):
            self.order(1)
        with self.assertRaisesRegex(ValueError, "Gross"):
            self.order(2, symbol="TCS")
        self.order(1, symbol="TCS")
        self.limits(max_gross=300_000)
        self.assertEqual(view(self.account)["orders"][1]["status"], "CANCELLED")
        self.assertEqual(view(self.account)["summary"]["reserved"], 0)

    def test_daily_lock_marks_open_losses_and_resets_on_ist_date(self):
        self.limits(daily_loss=10_000)
        self.order(5)
        self.order(1, kind="LIMIT", price=90_000)
        self.tick(98_000)
        v = view(self.account)
        self.assertTrue(v["summary"]["loss_locked"])
        self.assertEqual(v["orders"][0]["status"], "CANCELLED")
        self.assertEqual(v["summary"]["day_pnl"], -10_000)
        self.order(2, "SELL")
        self.tick(105_000)
        with self.assertRaisesRegex(ValueError, "Daily loss"):
            self.order(1)
        self.now = "2026-12-23T18:30:01+00:00"
        preview = self.account.copy()
        roll_day(preview, self.now)
        self.assertEqual(view(preview)["summary"]["day"], "2026-12-24")
        self.assertFalse(preview["loss_locked"])
        self.assertTrue(self.account["loss_locked"])
        self.order(1)
        self.assertEqual(view(self.account)["summary"]["day_pnl"], 0)

    def test_halt_cancels_both_sides_and_releases_commitments(self):
        self.order(4)
        self.order(1, "SELL", "LIMIT", 110_000)
        self.order(1, "BUY", "LIMIT", 90_000)
        self.act("halt", enabled=True)
        v = view(self.account)
        self.assertEqual(v["summary"]["open_orders"], 0)
        self.assertEqual(v["positions"][0]["available"], 4)
        self.assertEqual(v["summary"]["reserved"], 0)
        self.tick(125_000)
        with self.assertRaisesRegex(ValueError, "halted"):
            self.order(1, "SELL")
        self.act("halt", enabled=False)
        self.order(1, "SELL")
        self.assertEqual(view(self.account)["summary"]["realized"], 25_000)

    def test_invalid_input_does_not_mutate_account(self):
        for call in (lambda: self.order(0), lambda: self.order(True),
                     lambda: self.order(1, price=1), lambda: self.order(1, kind="LIMIT"),
                     lambda: self.order(1, symbol="TCS"), lambda: self.tick(1.5),
                     lambda: self.tick(1, -3), lambda: self.limits(max_order=0),
                     lambda: self.act("halt", enabled=1), lambda: self.act("live"),
                     lambda: self.act("cancel", order_id=9999)):
            before = json.dumps(self.account)
            with self.assertRaises(ValueError):
                call()
            self.assertEqual(json.dumps(self.account), before)

    def test_reconciliation_and_json_restart(self):
        self.order(3)
        self.order(4, kind="LIMIT", price=93_000)
        restored = json.loads(json.dumps(self.account))
        self.assertEqual(view(restored), view(self.account))
        restored["journal"][1]["amount"] += 1
        self.assertFalse(view(restored)["integrity"]["ok"])
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            apply(restored, dict(action="halt", enabled=True), NOW)

    def test_journal_is_append_only_and_view_is_detached(self):
        self.account = new_account()
        opening = json.loads(json.dumps(self.account["journal"]))
        self.tick(100_000)
        self.order(4)
        self.assertEqual(self.account["journal"][:1], opening)
        before = json.loads(json.dumps(self.account["journal"]))
        self.order(2, "SELL")
        projection = view(self.account)
        projection["journal"][-1]["amount"] = 0
        projection["orders"][0]["filled"] = 0
        projection["quotes"]["INFY"]["price"] = 1
        self.assertEqual(self.account["journal"][:len(before)], before)
        self.assertEqual(self.account["orders"][-1]["filled"], 2)
        self.assertEqual(self.account["quotes"]["INFY"]["price"], 100_000)

    def test_deterministic_mixed_sequence(self):
        rng = random.Random(322)
        for i in range(120):
            if i % 2 == 0:
                self.tick(rng.randrange(89_000, 106_000), rng.randrange(1, 6))
            else:
                side, kind = rng.choice(["BUY", "SELL"]), rng.choice(["LIMIT", "MARKET", "STOP"])
                price = None if kind == "MARKET" else rng.randrange(89_000, 106_000)
                before = json.dumps(self.account)
                try:
                    self.order(rng.randint(1, 4), side, kind, price)
                except ValueError:
                    self.assertEqual(before, json.dumps(self.account))
            v = view(self.account)
            self.assertTrue(v["integrity"]["ok"])
            balance = v["summary"]
            self.assertGreaterEqual(balance["available"], 0)
            self.assertEqual(balance["equity"],
                             self.account["initial"] + balance["realized"] + balance["unrealized"])
