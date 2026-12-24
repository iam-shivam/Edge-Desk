"""Offline tests of the frozen-snapshot risk model and its coverage limits."""
from copy import deepcopy
from datetime import date, timedelta
import json
import unittest

from edgedesk.derivatives import option_math
from edgedesk.risk.risk_engine import calculate


def stock(symbol="INFY", units=5, spot=100):
    return dict(symbol=symbol, kind="EQ", units=units, entry=95, spot=spot)


def option(kind="CE", units=2, **changes):
    return dict(symbol="NIFTY", kind=kind, units=units, entry=218.21, spot=25000, strike=25000,
                days=7, expiry="2026-01-13", iv=15, rate=6, dividend=1.2) | changes


def book(*positions, cash=50000, costs=10, history=None, spot_pct=0, iv_pp=0, days=0):
    return dict(as_of="2026-01-06T15:30:00+05:30", cash=cash, costs=costs,
                positions=list(positions), history=history,
                shock=dict(spot_pct=spot_pct, iv_pp=iv_pp, days=days))


def prices(**paths):
    dates = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(253)]
    return dict(dates=dates, prices=paths, source="fictional fixture")


class RepricingTests(unittest.TestCase):
    def test_replay_is_deterministic_and_zero_shock_is_identity(self):
        data = book(stock(), option(), option("PE", -1))
        saved = deepcopy(data)
        r = calculate(data)
        self.assertEqual(data, saved)
        self.assertEqual(r, calculate(json.loads(json.dumps(data))))
        self.assertEqual(r, json.loads(json.dumps(r, allow_nan=False)))
        self.assertEqual(len(r["grid"]), 15)
        self.assertEqual(r["grid"][7], r["scenario"])
        self.assertEqual(r["scenario"]["nav"], r["nav"])
        self.assertEqual(r["scenario"]["pnl"], 0)
        self.assertEqual(r["scenario"]["pct"], 0)
        self.assertTrue(all(p["impact"] == 0 for p in r["positions"]))
        self.assertFalse(r["history"]["available"])

    def test_equity_value_costs_greeks_and_concentration(self):
        r = calculate(book(stock(), stock("TCS", 10, 200), stock(units=5),
                           cash=1010, costs=10, spot_pct=-10, days=3, iv_pp=2))
        self.assertEqual(r["nav"], 4000)
        self.assertEqual(r["gross_value"], 3000)
        self.assertEqual(r["market_value"], 3000)
        self.assertEqual(r["unrealized"], (100 - 95) * 10 + (200 - 95) * 10 - 10)
        self.assertEqual(r["greeks"]["INFY"], dict(delta=10, gamma=0, theta=0, vega=0, rho=0))
        self.assertEqual(r["concentration"][0]["symbol"], "TCS")
        self.assertAlmostEqual(r["concentration"][0]["pct"], 200 / 3)
        self.assertEqual([p["impact"] for p in r["positions"]], [-50, -200, -50])
        self.assertEqual(r["scenario"]["nav"], 3700)
        self.assertEqual(r["scenario"]["pct"], -7.5)
        self.assertEqual([c["pnl"] for c in r["grid"][:3]], [-300] * 3)

    def test_joint_spot_iv_time_shock_full_repricing(self):
        r = calculate(book(option("CE", -50), option("PE", 25), stock(),
                           spot_pct=5, iv_pp=3, days=2))
        now = [option_math.evaluate(k, 25000, 25000, 7 / 365, .06, .012, .15) for k in ("CE", "PE")]
        then = [option_math.evaluate(k, 26250, 25000, 5 / 365, .06, .012, .18) for k in ("CE", "PE")]
        self.assertAlmostEqual(r["nav"], 49990 + 500 - 50 * now[0]["price"] + 25 * now[1]["price"])
        self.assertAlmostEqual(r["gross_value"], 500 + 50 * now[0]["price"] + 25 * now[1]["price"])
        for name, value in r["greeks"]["NIFTY"].items():
            self.assertAlmostEqual(value, -50 * now[0][name] + 25 * now[1][name])
        expected = 49990 + 525 - 50 * then[0]["price"] + 25 * then[1]["price"]
        self.assertAlmostEqual(r["scenario"]["nav"], expected)
        self.assertAlmostEqual(sum(p["impact"] for p in r["positions"]), expected - r["nav"])

    def test_expiry_and_past_expiry_use_intrinsic_without_iv_floor(self):
        for days in (7, 8):
            for spot_pct, settlement in [(5, -2500), (-5, 3750)]:
                r = calculate(book(option("CE", -2), option("PE", 3), days=days,
                                   iv_pp=-20, spot_pct=spot_pct))
                self.assertEqual(r["scenario"]["nav"], 49990 + settlement)
                self.assertTrue(any("intrinsic" in w for w in r["warnings"]))

    def test_nonpositive_iv_does_not_count_as_zero_value_or_partial_portfolio(self):
        r = calculate(book(option(iv=4), stock(), spot_pct=-5, iv_pp=-4))
        self.assertIn("IV", r["scenario"]["error"])
        self.assertIsNone(r["scenario"]["pnl"])
        self.assertIsNone(r["scenario"]["nav"])
        self.assertTrue(all(p["impact"] is None for p in r["positions"]))
        self.assertEqual(sum(bool(c["error"]) for c in r["grid"]), 5)
        self.assertEqual(r["grid"][7]["nav"], r["nav"])

    def test_non_positive_nav(self):
        r = calculate(book(option(units=-1), cash=0, spot_pct=5))
        self.assertLess(r["nav"], 0)
        self.assertLess(r["scenario"]["pnl"], 0)
        self.assertIsNone(r["scenario"]["pct"])
        self.assertTrue(any("NAV" in w for w in r["warnings"]))

    def test_reject_inconsistent_or_missing_inputs(self):
        for data in [book(), book(stock(units=-1)), book(option(units=0)),
                     book(stock(), stock(spot=101)), book(option(iv=0)),
                     book(option(days=0)), book(option(iv=None)), book(option(kind="FUT")),
                     book(stock(), days=-1), book(stock(), spot_pct=-100),
                     book(stock(), cash=float("inf")), book(stock(spot=float("nan")))]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                calculate(data)


class HistoryTests(unittest.TestCase):
    def test_empirical_tail_boundaries_with_distinct_loss_ranks(self):
        # A current ₹1,000 position loses ₹1 through ₹13 once each, then stays flat.
        close = [100]
        for amount in range(1, 14):
            close.append(close[-1] * (1 - amount / 1000))
        close.extend([close[-1]] * (253 - len(close)))
        h = calculate(book(stock(units=10), history=prices(INFY=close)))["history"]
        self.assertTrue(h["available"])
        self.assertEqual(h["sessions"], 252)
        self.assertEqual(len(h["dates"]), 253)
        self.assertEqual(len(h["curve"]), 253)
        self.assertEqual(len(h["losses"]), 252)
        self.assertAlmostEqual(h["losses"][0], 1)
        self.assertAlmostEqual(h["losses"][12], 13)
        self.assertAlmostEqual(h["var95"], 1)
        self.assertAlmostEqual(h["es95"], (sum(range(2, 14)) + .6) / 12.6)
        self.assertAlmostEqual(h["var99"], 11)
        self.assertAlmostEqual(h["es99"], (13 + 12 + .52 * 11) / 2.52)

    def test_joint_moves_and_cash_diluted_drawdown(self):
        h = prices(INFY=[100, 200, 100] + [100] * 250, TCS=[100] * 253)
        stats = calculate(book(stock(), stock("TCS"), cash=1010, history=h))["history"]
        # High ₹2,500, trough ₹2,000. One historical shock loses 50% of ₹500.
        self.assertAlmostEqual(stats["drawdown_pct"], 20)
        self.assertEqual(stats["curve"][:3], [0, 0, 20])
        self.assertEqual(stats["losses"][:3], [-500, 250, 0])
        self.assertEqual((stats["peak"], stats["trough"]), ("2025-01-02", "2025-01-03"))
        self.assertEqual(stats["var99"], 0)
        self.assertAlmostEqual(stats["es99"], 250 / 2.52)
        h = prices(INFY=[100, 150] + [150] * 251, TCS=[100, 50] + [50] * 251)
        stats = calculate(book(stock(), stock("TCS"), history=h))["history"]
        self.assertEqual(stats["es99"], 0)

    def test_signed_loss_on_strictly_rising_history(self):
        h = prices(INFY=[1.001 ** i for i in range(253)])
        report = calculate(book(stock(), history=h))["history"]
        self.assertAlmostEqual(report["var95"], -.5)
        self.assertAlmostEqual(report["es95"], -.5)
        self.assertEqual(report["drawdown_pct"], 0)

    def test_missing_partial_out_of_order_or_future_history(self):
        valid = prices(INFY=[100] * 253)
        invalid = [None, prices(INFY=[100] * 252), prices(INFY=[0] + [100] * 252),
                   prices(INFY=[float("nan")] * 253), prices(TCS=[100] * 253),
                   valid | {"dates": valid["dates"][::-1]},
                   valid | {"dates": valid["dates"][:-1] + ["2027-02-02"]}]
        for history in invalid:
            r = calculate(book(stock(), history=history))
            self.assertEqual(r["market_value"], 500)
            self.assertFalse(r["history"]["available"])
            self.assertTrue(r["history"]["reason"])
            self.assertIsNone(r["history"]["es95"])
            self.assertNotIn("curve", r["history"])
            self.assertNotIn("losses", r["history"])
        mixed = calculate(book(stock(), option(), history=valid))
        self.assertFalse(mixed["history"]["available"])
        self.assertIn("equity-only", mixed["history"]["reason"])


if __name__ == "__main__":
    unittest.main()
