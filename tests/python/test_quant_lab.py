"""Cross-module tests for aligned clocks, offline publication and isolation."""
import json
import unittest
from datetime import datetime, timedelta
from math import sin
from unittest.mock import patch

from edgedesk.market import feeds
from edgedesk.analytics import quant_lab
from edgedesk.web import terminal
from edgedesk.market.research import SYMS


def bars(n, phase):
    return [[datetime(2020, 1, 1) + timedelta(days=i), 0, 0, 0,
             90 + i * .08 + sin(i * .2 + phase) + sin(i * .41 * phase), 0]
            for i in range(n)]


class QuantTests(unittest.TestCase):
    def test_inner_join_on_date(self):
        series = {"A": bars(5, 1)[1:][::-1], "B": bars(4, 2)}
        dates, data, excluded = quant_lab.align(series, ["A", "B"])
        self.assertEqual(dates, ["2020-01-02", "2020-01-03", "2020-01-04"])
        self.assertEqual(excluded, ["2020-01-01", "2020-01-05"])
        self.assertEqual(data["A"], [r[4] for r in bars(4, 1)[1:]])
        self.assertEqual(data["B"], [r[4] for r in bars(4, 2)[1:]])

    def test_invalid_inputs_fail_closed(self):
        a = bars(380, 1)
        broken = bars(380, 2)
        broken[1][4] = float("nan")
        for b in ([], broken, a + a[:1], bars(377, 2)):
            q = quant_lab.build({"A": a, "B": b}, 10, ["A", "B"])
            self.assertTrue(q["errors"])
            self.assertNotIn("pairStudy", q)
            self.assertFalse(q["simulations"])
            json.dumps(q, allow_nan=False)

    def test_missing_sessions_and_independent_windows(self):
        a, b = bars(381, 1), bars(381, 2)
        q = quant_lab.build({"A": a, "B": b[:88] + b[89:]}, 10, ["A", "B"])
        self.assertNotIn("pairStudy", q)
        self.assertNotIn("portfolio", q)
        self.assertIn("Incomplete prices", q["errors"][0])
        q = quant_lab.build({"A": a, "B": b[:379]}, 10, ["A", "B"])
        self.assertIn("pairStudy", q)
        self.assertNotIn("portfolio", q)
        self.assertIn("Incomplete latest", q["errors"][0])

    def test_demo_offline_integration(self):
        with patch("edgedesk.market.feeds.request", side_effect=AssertionError("Network call")):
            bundle = feeds.daily_bundle(10, demo=True)
        q = bundle["quant"]
        self.assertFalse(q["errors"])
        self.assertEqual(set(bundle["histories"]), set(SYMS))
        self.assertEqual(len(q["pairStudy"]["pairs"]), 15)
        self.assertEqual(q["portfolio"]["test_end"], q["pairStudy"]["test_end"])
        self.assertEqual(len(q["simulations"]), 3)
        for simulations in q["simulations"].values():
            self.assertEqual(set(simulations), {"21", "63", "126"})
            for size, risk in simulations.items():
                self.assertEqual(risk["horizon"], int(size))
                self.assertEqual(risk["history_days"], 252)
                self.assertEqual(sum(b[2] for b in risk["histogram"]), 1500)
        self.assertNotIn("notifications", bundle)
        json.dumps(bundle, allow_nan=False)

    def test_shock_outside_calibration(self):
        series = {"A": bars(410, 1), "B": bars(410, 2)}
        def capture(prices, weights, horizon):
            return (prices, weights, horizon)
        with patch("edgedesk.analytics.quant_lab.risk_paths.simulate", side_effect=capture):
            first = quant_lab.build(series, 10, series)
            for row in series["A"][-126:]:
                row[4] *= 2
            second = quant_lab.build(series, 10, series)
        self.assertEqual(first["simulations"], second["simulations"])
        self.assertEqual(first["simulations"]["Equal weight"]["21"][0]["A"],
                         [r[4] for r in series["A"][-380:-127]])
        self.assertNotEqual(first["portfolio"]["models"]["Equal weight"]["net"],
                            second["portfolio"]["models"]["Equal weight"]["net"])

    def test_failed_symbol_preserves_individual_data(self):
        names = list(SYMS)
        def history(s):
            if s == names[0]:
                raise OSError()
            return bars(380, 1)
        with patch("edgedesk.market.feeds.public_history", side_effect=history) as fetch, \
                patch("edgedesk.market.feeds.walk", return_value={"folds": [1]}), \
                patch("edgedesk.market.feeds.compare", return_value={"done": True}):
            bundle = feeds.daily_bundle(10)
        self.assertEqual(fetch.call_count, len(SYMS))
        self.assertIn(names[0], bundle["quant"]["errors"][0])
        self.assertTrue(bundle["histories"][names[1]]["comparison"])

    def test_worker_clears_failed_results_and_embeds_report(self):
        with patch.object(terminal, "STATE", {"health": {}, "quant": {"end": "old"}}):
            result = {"histories": {}, "quant": {"errors": ["No sample"]}}
            self.assertEqual(terminal.publish("histories", lambda: result), "Partial")
            self.assertNotIn("end", terminal.STATE["quant"])
            page = terminal.page(True)
            self.assertIn("function quantView()", page)
            self.assertNotIn('src="/quant.js"', page)
            self.assertIn("No sample", page)
            self.assertIn("Unavailable", terminal.publish("histories", lambda: 1/0))
            self.assertFalse(terminal.STATE["histories"])
            self.assertTrue(terminal.STATE["quant"]["errors"])
