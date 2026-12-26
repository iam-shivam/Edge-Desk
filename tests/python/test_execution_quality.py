"""Cost arithmetic uses integer half-paise and side-signed benchmarks."""
import unittest

from edgedesk.trading.execution_quality import ticket, totals


def example(side="BUY", **overrides):
    order = dict(id=1, symbol="INFY", side=side, kind="LIMIT", tif="IOC", qty=6,
                 filled=5, value=502, at="2026-02-01T10:10:00+05:30", status="CANCELLED")
    order.update(overrides)
    return order


def fills():
    return [dict(qty=3, amount=300, at="2026-02-01T10:10:00.125+05:30", fee=1),
            dict(qty=2, amount=202, at="2026-02-01T10:10:01+05:30", fee=2)]


class QualityTests(unittest.TestCase):
    def test_partial_fill_spread_opportunity_and_fees(self):
        r = ticket(example(), fills(), 99, 101, 103)
        self.assertEqual((r["vwap"], r["first_ms"], r["fill_pct"]), (100.4,125,83.33))
        self.assertEqual((r["execution_cost2"],r["opportunity2"],r["shortfall2"]), (4,6,16))
        self.assertEqual((r["slippage_bps"], r["effective_spread_bps"]), (40,80))
        self.assertEqual(totals([r])["shortfall2"], 16)

    def test_sell_reverses_direction_but_fees_remain_positive(self):
        r = ticket(example("SELL"), fills(), 99, 101, 103)
        self.assertEqual((r["execution_cost2"], r["opportunity2"],r["shortfall2"]), (-4,-6,-4))
        self.assertEqual(r["slippage_bps"], -40)

    def test_half_paise_is_preserved_and_replacement_excludes_missed_quantity(self):
        r = ticket(example(), fills(), 100, 101, 104, replaced=True)
        self.assertEqual((r["execution_cost2"], r["opportunity2"],r["shortfall2"]), (-1,0,5))
        self.assertEqual(totals([r,r])["execution_cost2"], -2)

    def test_open_and_missing_marks_do_not_become_zero_cost(self):
        for args in ((example(status="PARTIAL"),99,101,103),(example(),None,101,103),
                     (example(),99,101,None)):
            row = ticket(args[0], fills(), *args[1:])
            self.assertIsNone(row["shortfall2"])
            self.assertIsNone(totals([row])["shortfall2"])
        self.assertIsNone(totals([])["fill_pct"])

    def test_unfilled_and_inconsistent_orders(self):
        row = ticket(example(filled=0, value=0), [], 99,101,102)
        self.assertEqual(row["shortfall2"], 24)
        self.assertIsNone(row["vwap"])
        self.assertIsNone(row["slippage_bps"])
        with self.assertRaises(ValueError):
            ticket(example(value=503), fills(), 99,101,103)

    def test_weight_by_arrival_notional(self):
        a = ticket(example(), fills(), 99,101,101)
        b = ticket(example(), fills(), 100,102,103)
        self.assertAlmostEqual(totals([a,b])["slippage_bps"], -10000/1005, places=4)
