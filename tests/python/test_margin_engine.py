"""Fictional margin arithmetic. Pure Python and deterministic timesteps."""
from copy import deepcopy
import unittest

from edgedesk.risk import margin_engine as m

T = 1800000000


class MarginTests(unittest.TestCase):
    def setUp(self):
        self.s = m.new(T)

    def act(self, action, at=T, **cmd):
        self.s, receipt = m.apply(self.s, dict(action=action, **cmd), at)
        return receipt

    def buy(self, qty=350):
        self.act("reserve", symbol="INFY", qty=qty)
        self.act("fill", order=1, qty=qty)

    def test_reservation_partial_fill_cancel_close_and_pnl(self):
        self.act("reserve", symbol="INFY", qty=300)
        self.assertEqual(m.report(self.s,T)["reserved"],750000)
        self.act("fill", order=1, qty=100)
        r = m.report(self.s,T)
        self.assertEqual((r["reserved"],r["initial"],r["maintenance"]), (500000,750000,700000))
        self.assertEqual(r["exposure"],3000000)
        self.act("cancel", order=1)
        self.act("mark", symbol="INFY", price=10501)
        self.act("close", symbol="INFY", qty=65)
        r = m.report(self.s,T)
        self.assertEqual((r["realized"],r["unrealized"],r["day_pnl"]), (32565,17535,50100))
        self.assertEqual(r["initial"],91884)
        self.assertEqual(r["reserved"],0)
        self.assertEqual(m.report(self.s,T+86400)["day_pnl"],0)
        self.act("close", symbol="INFY", qty=35)
        self.assertEqual(m.report(self.s,T)["equity"],1050100)

    def test_initial_boundary_and_reservation_reprice(self):
        self.act("reserve", symbol="INFY", qty=400)
        snapshot = deepcopy(self.s)
        with self.assertRaises(ValueError):
            self.act("reserve", symbol="INFY", qty=1)
        self.assertEqual(snapshot,self.s)
        self.act("mark", symbol="INFY", price=12000)
        self.assertEqual(m.report(self.s,T)["shortfall"],200000)
        with self.assertRaises(ValueError):
            self.act("fill", order=1, qty=1)
        self.assertEqual(self.act("cancel", order=1)["status"], "RECOVERED")

    def test_call_restriction_cure_and_haircut_breach(self):
        self.buy()
        self.assertEqual(self.s["status"],"WARNING")
        notice = self.act("mark", symbol="INFY", price=8000)
        self.assertEqual((notice["status"],notice["shortfall"]),("MARGIN_CALL",260000))
        self.assertEqual(self.s["call"]["deadline"],T+300)
        self.act("fund", amount=260000)
        self.assertEqual(self.s["status"],"MARGIN_CALL")
        self.assertEqual(self.act("advance", minutes=5)["status"],"RESTRICTED")
        with self.assertRaises(ValueError):
            self.act("reserve", symbol="INFY", qty=1)
        self.assertEqual(self.act("pledge",symbol="GILT",qty=20)["status"],"RECOVERED")
        self.assertIsNone(self.s["call"])
        with self.assertRaises(ValueError):
            self.act("release",symbol="GILT",qty=10)
        self.act("mark",symbol="INFY",price=7500)
        self.act("haircut", symbol="GILT", bp=10000)
        self.assertEqual(self.s["calls"],2)
        self.assertEqual(m.report(self.s,T)["eligible"],0)
        self.act("close",symbol="INFY",qty=350)
        self.assertEqual(self.s["status"],"RECOVERED")

    def test_haircut_rounding_collateral_cap_and_unpledge(self):
        self.act("mark", symbol="ETF", price=10001)
        self.act("pledge", symbol="ETF", qty=1)
        self.assertEqual(m.report(self.s,T)["eligible"],7500)
        self.act("pledge", symbol="ETF", qty=199)
        r = m.report(self.s,T)
        self.assertEqual((r["eligible"],r["capital"]),(m.CAP,1000000))
        self.assertGreater(r["collateral"][1]["capped"],0)
        with self.assertRaises(ValueError):
            self.act("pledge", symbol="ETF", qty=1)
        self.act("release", symbol="ETF", qty=200)
        self.assertEqual(m.report(self.s,T)["eligible"],0)
        with self.assertRaises(ValueError):
            self.act("release", symbol="ETF", qty=1)

    def test_stale_marks_block_additions_but_allow_cancellations(self):
        self.act("reserve", symbol="TCS", qty=2)
        late = T+m.STALE_SECONDS
        self.assertEqual(m.report(self.s,late)["stale"],["TCS"])
        with self.assertRaises(ValueError):
            self.act("fill", at=late, order=1, qty=2)
        self.act("cancel", at=late, order=1)
        with self.assertRaises(ValueError):
            self.act("reserve", at=late, symbol="INFY", qty=1)
        self.act("refresh", at=late)
        self.act("reserve", at=late, symbol="INFY", qty=1)

    def test_portfolio_stress_and_configurable_addons(self):
        self.act("policy", policy=dict(m.DEFAULT,threshold=100000))
        self.act("reserve",symbol="TCS",qty=10)
        self.act("fill",order=1,qty=10)
        r = m.report(self.s,T)
        self.assertEqual((r["initial"],r["concentration"]),(58000,5000))
        self.act("pledge", symbol="ETF", qty=10)
        self.act("reserve",symbol="INFY",qty=80)
        self.act("fill",order=2,qty=80)
        original = deepcopy(self.s)
        shocked = m.stress(self.s,-2500,500,1500)
        self.assertLess(shocked["change"],0)
        self.assertEqual(self.s,original)
        with self.assertRaises(ValueError):
            self.act("policy",policy=dict(m.DEFAULT,maintenance=3000))

    def test_walkthrough_and_reset(self):
        r = m.example()
        self.assertEqual((r["equity"],r["available"],r["eligible"]),(750000,50000,450000))
        self.assertEqual(r["status"],"RECOVERED")
        self.buy()
        self.act("reset")
        self.assertEqual(self.s,m.new(T))
