"""Pure book consolidation and routing policy invariants."""
import unittest

from edgedesk.trading import routing


class VenuePolicyTests(unittest.TestCase):
    def venues(self):
        at = "2026-12-23T09:45:00+05:30"
        return [routing.quote(v,routing.ladder(148001,v).external(),0,"OPEN",at,at)
                for v in routing.VENUES]

    def test_grid_and_consolidation_conserve_quantity(self):
        venues = self.venues()
        for side in ("bids","asks"):
            for v in venues:
                self.assertTrue(all(l["price"]%v["tick"] == 0 for l in v[side]))
            levels = routing.consolidated(venues)[side]
            self.assertEqual(sum(l["qty"] for l in levels),
                             sum(l["qty"] for v in venues for l in v[side]))
            self.assertEqual([l["price"] for l in levels],
                             sorted({l["price"] for l in levels},reverse=side=="bids"))

    def test_cost_can_beat_top_quote_after_fees_and_speed_is_distinct(self):
        venues = self.venues()
        for v in venues:
            v["asks"] = [dict(price={"A":150010,"B":150010,"C":150005}[v["venue"]],qty=10)]
        buy = dict(side="BUY",qty=4,price=150010)
        for policy,expected in [("COST","B"),("BALANCED","A"),("SPEED","A")]:
            d = routing.plan(dict(buy,policy=policy), venues)
            self.assertEqual(d["legs"][0]["venue"],expected)
            self.assertEqual(d["net"],d["gross"]+d["fees"])
        sell = routing.plan(dict(side="SELL",price=147975,qty=9,policy="COST"),venues)
        self.assertEqual(sell["net"],sell["gross"]-sell["fees"])

    def test_order_invariants_across_limits_and_partial_depth(self):
        venues = self.venues()
        venues[1].update(status="OFFLINE",eligible=False)
        with self.assertRaises(ValueError):
            routing.plan(dict(side="BUY",qty=1,price=100,policy="SPEED"),venues+venues[:1])
        for policy in routing.POLICIES:
            for qty in (1,11,1000):
                for side in ("BUY","SELL"):
                    for price in (147999,148001,148004,148011):
                        cmd = dict(side=side,qty=qty,price=price,policy=policy)
                        d = routing.plan(cmd,venues)
                        self.assertEqual(d["routed"]+d["remainder"],qty)
                        self.assertEqual(d["routed"],sum(l["qty"] for l in d["legs"]))
                        self.assertEqual(d,routing.plan(cmd,venues[::-1]))
                        for leg in d["legs"]:
                            self.assertNotEqual(leg["venue"],"B")
                            for row in leg["levels"]:
                                self.assertTrue(row["price"]<=price if side=="BUY" else row["price"]>=price)
