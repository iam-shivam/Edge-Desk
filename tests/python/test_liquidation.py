"""Synthetic margin risk, deterministic partial closes and recovery boundaries."""
from copy import deepcopy
import unittest

from edgedesk.risk import margin_engine as m, portfolio_margin

T = 1800000000


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.s = m.new(T)

    def act(self, action, at=T, **params):
        self.s, receipt = m.apply(self.s, dict(action=action, **params), at)
        return receipt

    def configure(self, **changes):
        return self.act("controls", controls=dict(self.s["controls"], **changes))

    def buy(self, symbol="INFY", qty=350):
        order = self.s["next_order"]
        self.act("reserve", symbol=symbol, qty=qty)
        self.act("fill", order=order, qty=qty)

    def breach(self, price=8000):
        self.buy()
        self.act("mark", symbol="INFY", price=price)
        self.act("advance", minutes=5)

    def test_manual_by_default_exact_minimum_and_reset(self):
        self.breach()
        before = deepcopy(self.s)
        with self.assertRaises(ValueError):
            self.act("liquidate")
        self.assertEqual(before, self.s)
        self.configure(automatic=True, clip=350)
        plan = m.report(self.s, T)["recovery"]["plan"]
        self.assertEqual((plan["qty"], plan["available"], plan["covers"]), (200, 0, True))
        self.assertEqual(m.project_sale(self.s, "INFY", 199, 0)["available"], -2000)
        sale = self.act("liquidate")
        self.assertEqual(sale["liquidation"], plan)
        self.assertEqual((sale["status"], sale["available"]), ("RECOVERED", 0))
        self.assertEqual(self.s["positions"]["INFY"]["qty"], 150)
        self.assertIsNone(self.s["next_slice"])
        self.act("reset")
        self.assertEqual(self.s, m.new(T))

    def test_slices_replan_after_topup_and_reject_early_execution(self):
        self.configure(automatic=True)
        self.buy()
        self.act("mark", symbol="INFY", price=8000)
        self.assertEqual(m.report(self.s, T)["recovery"]["phase"], "GRACE")
        with self.assertRaises(ValueError):
            self.act("liquidate", at=T+299)
        self.act("deadline", at=T+300)
        self.assertEqual(self.act("liquidate", at=T+300)["liquidation"]["qty"], 100)
        with self.assertRaises(ValueError):
            self.act("liquidate", at=T+304)
        self.act("fund", at=T+304, amount=100000)
        receipt = self.act("liquidate", at=T+305)
        self.assertEqual((receipt["liquidation"]["qty"], receipt["status"]), (50, "RECOVERED"))
        self.assertEqual(self.s["totals"]["shares"], 150)

    def test_cancel_before_sale_and_collateral_cure(self):
        self.configure(automatic=True)
        self.buy(qty=100)
        self.act("reserve", symbol="RELIANCE", qty=240)
        self.act("mark", symbol="RELIANCE", price=15000)
        self.act("advance", minutes=5)
        self.assertEqual(self.act("liquidate")["liquidation"]["kind"], "cancel")
        self.assertEqual(self.s["totals"]["shares"], 0)
        self.assertIsNone(self.s["call"])
        self.act("reset")
        self.configure(automatic=True)
        self.breach()
        self.act("pledge", symbol="GILT", qty=50)
        with self.assertRaises(ValueError):
            self.act("liquidate")
        self.assertEqual(self.s["positions"]["INFY"]["qty"], 350)

    def test_pause_when_stale_restart_on_refresh_disable_immediately(self):
        self.configure(automatic=True)
        self.breach()
        late = T + 601
        paused = self.act("liquidate", at=late)
        self.assertEqual(paused["liquidation"]["kind"], "pause")
        self.assertIsNone(self.s["next_slice"])
        self.assertEqual(m.report(self.s, late)["recovery"]["phase"], "STALE")
        self.act("refresh", at=late)
        self.assertEqual(self.s["next_slice"], late+300)
        self.act("controls", at=late, controls=dict(m.CONTROLS))
        self.assertIsNone(self.s["next_slice"])
        self.assertEqual(self.s["totals"]["sales"], 0)

    def test_default_after_exhaustion_requires_virtual_funding(self):
        self.configure(automatic=True, clip=500)
        self.breach(5000)
        self.act("liquidate")
        r = m.report(self.s, T)
        self.assertEqual((r["equity"], r["market"], r["recovery"]["phase"]), (-750000, 0, "DEFAULTED"))
        self.assertIsNone(self.s["next_slice"])
        self.assertEqual(self.act("fund", amount=800000)["status"], "RECOVERED")

    def test_cost_charged_once_and_full_pnl_reconciliation(self):
        self.configure(automatic=True, cost_bp=25, clip=500)
        self.breach()
        preview = m.report(self.s, T)["recovery"]["plan"]
        self.assertEqual((preview["qty"], preview["cost"]), (203, 4060))
        r = self.act("liquidate")
        self.assertEqual(r["equity"], 300000-4060)
        self.assertEqual(r["available"], preview["available"])
        self.assertEqual(self.s["totals"]["cost"], 4060)
        self.assertEqual(m.report(self.s, T)["pnl"], -704060)

    def test_long_only_covariance_floor_scenario_and_working_reserve(self):
        self.buy(qty=100)
        self.buy("TCS", 50)
        self.act("reserve", symbol="RELIANCE", qty=4)
        classic = m.report(self.s, T)
        self.configure(portfolio=True, correlation=0)
        r = m.report(self.s, T)
        p = r["portfolio"]
        self.assertEqual(p["effective"], 1600000)
        self.assertEqual(p["worst"], "Technology stress")
        self.assertEqual((p["normal"], p["worst_loss"], p["scenario_addon"]), (400000, 450000, 50000))
        self.assertEqual((p["liquidity"], p["reserves"]), (15000, 12500))
        self.assertEqual((r["initial"], r["maintenance"]), (477500, 387500))
        self.assertEqual(r["reserved"], classic["reserved"])
        self.assertEqual(p["free_change"], r["available"]-classic["available"])
        self.configure(correlation=10000)
        self.assertEqual(m.report(self.s, T)["initial"], classic["initial"])
        self.assertEqual(portfolio_margin.equivalent([10**13, 1], 0), 10**13+1)

    def test_credit_cap_drives_real_calls_and_preserves_inventory(self):
        self.act("pledge", symbol="GILT", qty=100)
        self.buy(qty=600)
        self.configure(portfolio=True, cap_bp=1000)
        r = m.report(self.s, T)
        self.assertEqual((r["eligible"], r["portfolio"]["credit_reduction"]), (150000, 750000))
        self.assertEqual(r["collateral"][0]["pledged"], 100)
        self.assertEqual(r["status"], "MARGIN_CALL")
        self.assertEqual(self.configure(portfolio=False)["status"], "RECOVERED")

    def test_portfolio_reduction_matches_exhaustive_preview(self):
        self.buy(qty=200)
        self.buy("TCS", 75)
        self.configure(automatic=True, portfolio=True, clip=300, cost_bp=20)
        self.act("mark", symbol="INFY", price=7500)
        self.act("advance", minutes=5)
        plan = m.report(self.s, T)["recovery"]["plan"]
        self.assertTrue(plan["covers"])
        self.assertEqual(plan["symbol"], "INFY")
        for qty in range(1, plan["qty"]):
            self.assertLess(m.project_sale(self.s, "INFY", qty, qty*15)["available"], 0)
        self.assertEqual(self.act("liquidate")["available"], plan["available"])

    def test_previous_journal_receipt_shape_unchanged(self):
        self.assertEqual(self.act("reserve", symbol="INFY", qty=350),
            dict(message="Reserved 350 INFY · order 1", action="reserve", at=T,
                 status="WARNING", transition="WARNING", equity=1000000, available=125000,
                 initial=875000, usage=8750, eligible=0, shortfall=0, call_id=None,
                 reserved_change=875000, collateral_change=0))
