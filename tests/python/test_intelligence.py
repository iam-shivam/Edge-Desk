"""Standard-library checks for paper analytics, limits, and detector boundaries."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from edgedesk.trading import impact, impact_lab, routing, surveillance


class ImpactTests(unittest.TestCase):
    def setUp(self):
        at = "2026-01-01T10:10:00+05:30"
        self.venues = [routing.quote(v, routing.ladder(150000, v).external(), 0, "OPEN", at, at)
                       for v in routing.VENUES]
        self.frame = dict(symbol="INFY", at=at, book=routing.consolidated(self.venues),
                          venues=self.venues)
        self.cfg = dict(symbol="INFY", qty=90, price=150100, side="BUY", slots=4, trials=10,
                        seed=67, scenario="NORMAL", policy="LIQUIDITY", retention=65, participation=20)

    def test_depletion_decay_grid_and_side(self):
        for side, sign in (("SELL",-1), ("BUY",1)):
            pressure = impact.evolve(impact.pending({}, side, 20), sign*20)
            self.assertEqual(impact.shift(pressure), 8*sign)
            for name, v in routing.VENUES.items():
                before = routing.ladder(150000, name)
                after = impact.reshape(before, pressure, v["tick"])
                key = "BUY" if side == "SELL" else "SELL"
                self.assertEqual(sum(x["qty"] for x in before.depth(key))-
                                 sum(x["qty"] for x in after.depth(key)), 13)
                self.assertTrue(all(px%v["tick"]==0 for _,_,px,_ in after.external()["lots"]))
                self.assertLess(after.prices("BUY")[0], after.prices("SELL")[0])
            for _ in range(30):
                pressure = impact.evolve(pressure, 0)
            self.assertFalse(any(pressure.values()))

    def test_liquidity_changes_rank_and_preview_preserves_cash_units(self):
        a, b, c = self.venues
        a.update(asks=[dict(price=149999, qty=1)], fee_ppm=0)
        b.update(asks=[dict(price=150000, qty=50)], fee_ppm=0)
        c["eligible"] = False
        self.assertEqual(routing.plan(dict(self.cfg, policy="COST"), self.venues)["legs"][0]["venue"], "A")
        plan = routing.plan(self.cfg, self.venues)
        self.assertEqual(plan["legs"][0]["venue"], "B")
        self.assertEqual(plan["routed"], 51)
        self.assertAlmostEqual(impact.estimate(plan, "BUY")["fill_pct"], 56.67)
        self.assertEqual(impact.metrics(dict(asks=[], bids=[]))["imbalance"], None)
        zero = routing.plan(dict(self.cfg, price=1), self.venues)
        self.assertIsNone(impact.estimate(zero, "BUY")["arrival_bp"])

    def test_reproducible_paired_stress_paths(self):
        src = impact_lab.freeze(self.frame)
        before = deepcopy(src)
        result = impact_lab.simulate(src, self.cfg)
        self.assertEqual(result, impact_lab.simulate(src, self.cfg))
        self.assertNotEqual(result, impact_lab.simulate(src, dict(self.cfg, seed=68)))
        for scenario in impact_lab.SCENARIOS:
            results = impact_lab.simulate(src, dict(self.cfg, scenario=scenario))["results"]
            self.assertEqual(results[0]["impact_bp"], 0)
            for r in results:
                ex = r["example"]
                self.assertLessEqual(r["p50"], r["p95"])
                self.assertLessEqual(r["p95"], r["p99"])
                self.assertEqual(ex["filled"] + ex["missed"], 90)
                self.assertLessEqual(ex["gross"], ex["filled"] * 150100)
                self.assertEqual([x["move"] for x in ex["trace"]],
                                 [x["move"] for x in results[0]["example"]["trace"]])
        self.assertEqual(src, before)

    def test_sell_limit_and_missing_fill_cost(self):
        src = impact_lab.freeze(self.frame)
        rows = impact_lab.simulate(src, dict(self.cfg, price=999999, side="SELL"))["results"]
        for row in rows:
            self.assertEqual(row["no_fill"], 10)
            self.assertIsNone(row["fill_bp"])
            self.assertIsNone(row["impact_bp"])
        with self.assertRaises(ValueError):
            impact_lab.freeze(dict(self.frame, book={"mid2":None}))


class SurveillanceTests(unittest.TestCase):
    def setUp(self):
        self.events = []

    def event(self, second, action, key, **fields):
        rev = len(self.events)+1
        when = datetime(2026,1,1,tzinfo=timezone.utc)+timedelta(seconds=second)
        cmd = dict(action=action, order_id=key, symbol="INFY", side="BUY", qty=1, kind="LIMIT",
                   price=10000-key, market={"lots":[[1,"BUY",10000,8]]})
        self.events.append(dict(revision=rev, at=when.isoformat(), command=cmd|fields,
                                accepted=True, receipt=dict(order_id=key)))

    def test_sequential_orders_are_not_layers_and_slow_cancels_excluded(self):
        for i in range(1,5):
            self.event(i, "exchange", i)
            self.event(i, "cancel", i)
        self.assertEqual([a["rule"] for a in surveillance.detect(self.events, [])], ["CANCEL"])
        for n, e in enumerate(self.events):
            e["at"] = (datetime.fromisoformat(e["at"])+timedelta(seconds=11*n)).isoformat()
        self.assertFalse(surveillance.detect(self.events, []))

    def test_ignore_auto_children_and_partial_fills(self):
        for i in range(1,4):
            self.event(i, "exchange", i)
        for i in range(4,9):
            self.event(i, "exchange", i, parent_id=1, tif="IOC")
        for i in range(1,4):
            self.event(9, "cancel", i)
        self.assertFalse(surveillance.detect(self.events, [
            dict(id="1-1", revision=1, qty=1, order_id=1, symbol="INFY")]))

    def test_baseline_precedes_trigger_and_groups_partial_fills(self):
        fills = []
        for i, qty in enumerate((1,2,1,1,2,6,1),1):
            self.event(i, "exchange", i, kind="MARKET")
            fills.append(dict(order_id=i, symbol="INFY", revision=i, qty=qty, id=str(i)))
        self.assertEqual(surveillance.detect(self.events, fills), [])
        fills.append(dict(order_id=6, symbol="INFY", revision=6, qty=6, id="6b"))
        case, = surveillance.detect(self.events, fills)
        self.assertEqual(case["rule"], "VOLUME")
        self.assertEqual(case["evidence"]["facts"]["executed"], 12)
        self.assertEqual(case, surveillance.detect(self.events[:6], fills)[0])

    def test_possible_spoof_requires_large_quote_and_opposite_execution(self):
        self.event(1, "exchange", 1, qty=24)
        self.event(2, "exchange", 2, side="SELL", kind="MARKET")
        self.event(3, "cancel", 1)
        self.events[1]["receipt"]["order_id"] = 2
        fills = [dict(id="2-2", order_id=2, symbol="INFY", revision=2, qty=1, amount=10000)]
        case, = surveillance.detect(self.events, fills)
        self.assertEqual(case["rule"], "SPOOFING")
        self.events[0]["command"]["qty"] = 23
        self.assertFalse(surveillance.detect(self.events, fills))

    def test_round_trips_exclude_auto_children_and_net_inventory(self):
        fills = []
        for i in range(1,7):
            self.event(i, "exchange", i, side="BUY" if i % 2 else "SELL", kind="MARKET")
            fills.append(dict(id=str(i), order_id=i, revision=i, qty=1, amount=10000, symbol="INFY"))
        case, = surveillance.detect(self.events, fills)
        self.assertEqual(case["rule"], "ROUND_TRIP")
        fills[-1].update(qty=2, amount=20000)
        self.assertFalse(surveillance.detect(self.events, fills))
        fills[-1].update(qty=1, amount=10000)
        self.events[-1]["command"]["parent_id"] = 9
        self.assertFalse(surveillance.detect(self.events, fills))
