"""Schedule arithmetic and TCA have no web server or SQL dependency."""
import unittest

from edgedesk.trading import parent_costs, slicing


class SlicingTests(unittest.TestCase):
    def test_adaptive_uses_only_the_best_price_and_respects_limit(self):
        market = {"lots":[[1,"SELL",105,1],[2,"SELL",105,2],[3,"SELL",110,20],[4,"BUY",95,20]]}
        p = dict(side="BUY", qty=12, slots=4, strategy="ADAPTIVE", price=115, index=0, filled=0)
        self.assertEqual(slicing.decision(p, market, 0), (3,3))
        self.assertEqual(slicing.decision(dict(p, price=100), market, 0), (3,0))
        self.assertEqual(slicing.decision(dict(p, side="SELL", price=90), market, 0), (3,6))
        self.assertEqual(slicing.decision(dict(p, index=3, filled=5), market, 0), (12,7))

    def test_volume_fallback_and_completion_with_small_quantities(self):
        weights, source = slicing.profile([], 6)
        self.assertEqual(source, "Synthetic U-curve")
        self.assertEqual(weights, weights[::-1])
        for method in ("TWAP", "VWAP"):
            total = 0
            for i in range(6):
                p = dict(qty=2, slots=6, index=i, filled=total, strategy=method, weights=weights)
                target, qty = slicing.decision(p, {}, 0)
                self.assertEqual(qty, target-total)
                total += qty
            self.assertEqual(total, 2)

    def test_signed_half_paise_attribution_and_missing_benchmark(self):
        p = dict(qty=4, side="BUY", filled=3, value=309, mid2=201, mark=105,
                 status="CANCELLED", timeline=[dict(order_id=7, mid2=205)])
        fills = {7:[dict(qty=3, amount=309, fee=4, components={"brokerage":4})]}
        buy = parent_costs.analyze(p, fills)
        sell = parent_costs.analyze(dict(p, side="SELL"), fills)
        self.assertEqual((buy["timing2"],buy["trading2"],buy["opportunity2"]), (12,3,9))
        self.assertEqual((buy["shortfall2"],sell["shortfall2"]), (32,-16))
        self.assertIsNone(parent_costs.analyze(dict(p, mid2=None), fills)["shortfall2"])
        self.assertIsNone(parent_costs.analyze(dict(p, status="PARTIAL"), fills)["shortfall2"])
        self.assertIsNone(slicing.midpoint2({"lots":[[1,"BUY",95,10]]}))
        with self.assertRaises(ValueError):
            parent_costs.analyze(dict(p, value=310), fills)
