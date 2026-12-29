"""Deterministic model and incremental window tests, no API dependencies."""
from datetime import datetime, timedelta, timezone
import json
import unittest

from edgedesk.trading import anomaly, surveillance


def event(i, *, accepted=False, side="BUY", qty=1, symbol="INFY", **extra):
    cmd = dict(action="order", symbol=symbol, qty=qty, side=side, kind="MARKET", **extra)
    at = (datetime(2026,1,5,tzinfo=timezone.utc)+timedelta(seconds=i)).isoformat()
    return dict(revision=i, command=cmd, receipt=dict(order_id=i, message="Order rejected"),
                accepted=accepted, at=at)


class DetectorTests(unittest.TestCase):
    def test_forest_and_holdout_are_deterministic(self):
        x = (50,19,9,0,7)
        s = anomaly.score(x)
        anomaly.fitted.cache_clear()
        self.assertEqual(anomaly.score(x), s)
        self.assertGreater(s, anomaly.score((1,2,0,0,2)))
        reasons = anomaly.explain(x, s)
        self.assertEqual(len(reasons), 5)
        self.assertGreater(reasons[0]["delta"], 0)
        first = anomaly.benchmark(60)
        second = anomaly.benchmark(72)
        self.assertLessEqual(second["fp"], first["fp"])
        self.assertLessEqual(second["tp"], first["tp"])
        self.assertEqual(sum(first[k] for k in ("tp","tn","fp","fn")), first["samples"])
        self.assertGreater(first["tp"], 0)
        self.assertIsNone(anomaly.drift([50]*31))
        self.assertGreater(anomaly.drift([90]*80), 0.25)

    def test_chunk_boundaries_preserve_dedup_and_policy(self):
        events = [event(i) for i in range(1,112)]
        policy = [dict(effective=8, version=2, config=dict(anomaly.DEFAULTS, cutoff=45))]
        full, tail = {}, {}
        expected = surveillance.detect(events, [], state=full, policies=policy)
        actual = []
        for e in events:
            actual += surveillance.detect([e], [], state=tail, policies=policy)
            tail = json.loads(json.dumps(tail))
        self.assertEqual(actual, expected)
        self.assertEqual(full, tail)
        self.assertEqual(len(tail["profile"]["history"]), 32)
        self.assertEqual(len(tail["profile"]["scores"]), 100)
        flags = [a for a in actual if a["rule"]=="ANOMALY"]
        self.assertEqual([a["revision"] for a in flags], [9,69])
        self.assertEqual(flags[0]["evidence"]["policy"], 2)
        self.assertEqual(len(flags[0]["evidence"]["explanation"]), 5)

    def test_size_rule_checks_prior_orders_and_reports_additional_coverage(self):
        baseline = [event(i, qty=4, accepted=True) for i in range(1,9)]
        for qty, expected in ((23,False),(24,True)):
            flags = surveillance.detect(baseline+[event(9,qty=qty)], [])
            self.assertEqual(any(a["rule"]=="SIZE" for a in flags), expected)
        comparison = anomaly.benchmark(64)["size_check"]["size"]
        self.assertGreater(comparison["combined"], comparison["forest"])
        self.assertFalse(anomaly.large_order(9, 1))

    def test_graph_excludes_auto_flow_and_rejections(self):
        events = [event(i, accepted=True, side="SELL" if i%2 else "BUY") for i in range(1,12)]
        events += [event(12, flow=True), event(13, parent_id=1), event(14)]
        state = {}
        surveillance.detect(events, [], state=state)
        report = anomaly.summary(state["profile"], 64)
        self.assertEqual(report["observed"], 12)
        self.assertEqual(len(report["edges"]), 2)
        self.assertEqual(report["edges"][0]["reverse"], 5)
        self.assertEqual(report["latest"][0]["graph"]["reversals"], {"INFY":10})

    def test_volume_baseline_and_own_fill_survive_checkpoint(self):
        state = {}
        events = [event(i, accepted=True) for i in range(1,7)]
        fills = [dict(order_id=i, qty=15 if i==6 else 1, amount=100*i, symbol="INFY",
                      id=str(i), revision=i) for i in range(1,7)]
        surveillance.detect(events[:5], fills[:5], state=state)
        rows = surveillance.detect(events[5:], fills[5:], state=json.loads(json.dumps(state)))
        self.assertEqual(rows, surveillance.detect(events, fills))
        self.assertEqual(rows[0]["rule"], "VOLUME")
