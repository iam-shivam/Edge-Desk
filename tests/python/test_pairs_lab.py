"""Offline checks for the pair screen, test clock and both legs of each fill."""

from datetime import date, timedelta
import json
from math import exp
from random import Random
import unittest

from edgedesk.analytics.pairs_lab import TEST, TRAIN, TRIALS, _null, _simulate, analyze


DATES = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(380)]


def prices():
    """Synthetic log-price pair with an AR(1) spread and a shared random walk."""
    g = Random(921)
    x, spread = 4, 0
    data = {"Z": [], "A": []}
    for _ in DATES:
        x += g.gauss(0, 0.01)
        spread = 0.8 * spread + g.gauss(0, 0.004)
        data["Z"].append(exp(x))
        data["A"].append(exp(0.7 + 0.9 * x + spread))
    return data


class ScreenTests(unittest.TestCase):
    def test_common_window_and_frozen_training(self):
        data = prices()
        report = analyze(DATES, data)
        self.assertEqual(report["train_start"], DATES[2])
        self.assertEqual(report["train_end"], DATES[TRAIN + 1])
        self.assertEqual(report["test_start"], DATES[-TEST])
        self.assertEqual(report["test_end"], DATES[-1])
        self.assertEqual(report["test_dates"], DATES[-TEST:])
        row = report["pairs"][0]
        self.assertTrue(row["eligible"])
        self.assertAlmostEqual(row["beta"], 0.9, delta=0.03)
        self.assertAlmostEqual(row["intercept"], 0.7, delta=0.1)
        self.assertTrue(1 <= row["half_life"] <= 30)
        self.assertGreater(row["correlation"], 0.8)
        self.assertEqual(len(row["spread_z"]), TEST)
        self.assertEqual(len(row["curve"]), TEST)
        self.assertEqual(row["z"], row["spread_z"][-1])
        self.assertEqual(row["curve"][0], 100)
        self.assertEqual(row["net"], round(row["curve"][-1] - 100, 2))
        data["A"][-1] *= 2
        updated = analyze(DATES, data)["pairs"][0]
        for key in ("beta", "intercept", "correlation", "df", "pvalue",
                    "p_adjusted", "half_life", "eligible", "reason"):
            self.assertEqual(row[key], updated[key])
        for key in ("spread_z", "curve"):
            self.assertEqual(row[key][:-1], updated[key][:-1])
        self.assertNotEqual(row["z"], updated["z"])

    def test_calibration_and_multiple_tests(self):
        # Sanity check against the approximate bivariate EG 5% cutoff near -3.35.
        self.assertAlmostEqual(_null()[int(0.05 * TRIALS)], -3.35, delta=0.18)
        data = prices()
        for seed, symbol in enumerate("BCDE"):
            g = Random(seed)
            x = 4
            values = []
            for _ in DATES:
                x += g.gauss(0, 0.01)
                values.append(exp(x))
            data[symbol] = values
        rows = analyze(DATES, data)["pairs"]
        self.assertEqual(len(rows), 15)
        self.assertTrue(any(r["simulated"] and not r["eligible"] for r in rows))
        for row in rows:
            self.assertGreaterEqual(row["pvalue"], 1 / (TRIALS + 1))
            self.assertEqual(row["p_adjusted"], min(row["pvalue"] * 15, 1))
            if row["p_adjusted"] > 0.05:
                self.assertFalse(row["eligible"])
        json.dumps(rows, allow_nan=False)

    def test_flat_or_identical_prices(self):
        data = prices()
        data["A"] = data["Z"][:]
        data["B"] = [1] * len(DATES)
        rows = analyze(DATES, data)["pairs"]
        for row in rows:
            self.assertFalse(row["simulated"])
            self.assertIsNone(row["net"])
            self.assertFalse(row["eligible"])
        json.dumps(rows, allow_nan=False)

    def test_inputs(self):
        self.assertEqual(analyze([], {})["pairs"], [])
        self.assertEqual(analyze(DATES[:100], {"A": [], "B": []})["pairs"], [])
        with self.assertRaises(ValueError):
            analyze(DATES[::-1], prices())
        with self.assertRaises(ValueError):
            analyze(DATES, prices(), cost=-1)
        data = prices()
        data["Z"].pop()
        with self.assertRaises(ValueError):
            analyze(DATES, data)
        for value in (0, -1, float("inf"), float("nan")):
            data["Z"].append(value)
            with self.assertRaises(ValueError):
                analyze(DATES, data)
            data["Z"].pop()


class FillTests(unittest.TestCase):
    def test_next_close_hedge_quantities_and_fees(self):
        # Previous z drives the next close. The signal prices are never fills.
        row = _simulate(DATES[:5], "A", "B", [50, 100, 150, 110, 70],
                        [50, 200, 200, 190, 60], [-2, -1, 0.4, 0, 0], 3, 20)
        self.assertEqual(row["count"], 1)
        trade = row["trades"][0]
        self.assertEqual(trade["signal"], DATES[0])
        self.assertEqual(trade["entry"], DATES[1])
        self.assertEqual(trade["exit"], DATES[3])
        self.assertEqual(trade["side"], "Long A / Short B")
        self.assertEqual(trade["reason"], "Mean reversion")
        # 25 long gains 2.50, 75 short gains 3.75. Opening and closing
        # gross are 100 and 98.75 respectively. One-way fee = 0.1%.
        self.assertAlmostEqual(trade["net"], 6.25 - 0.001 * 198.75, delta=0.000051)
        self.assertEqual(row["curve"][:3], [100, 99.9, 112.4])
        self.assertEqual(row["win"], 100)
        self.assertAlmostEqual(row["dd"], 100 * (1 - 106.05125 / 112.4), places=2)

    def test_stop_timeout_and_final_close(self):
        for z, reason, end in [
            ([2, 3.5, 2, 0], "Spread stop", 2),
            ([2] * 23, "Time limit", 21),
            ([2, 2, 2, 2], "Final close", 3)
        ]:
            stable = [100] * len(z)
            row = _simulate(DATES[:len(z)], "A", "B", stable, stable, z, 1, 10)
            self.assertEqual(row["count"], 1)
            self.assertEqual(row["trades"][0]["side"], "Long B / Short A")
            self.assertEqual(row["trades"][0]["reason"], reason)
            self.assertEqual(row["trades"][0]["exit"], DATES[end])
            self.assertEqual(row["net"], -0.1)
            self.assertEqual(row["win"], 0)

    def test_no_entry_beyond_stop_or_on_last_close(self):
        stable = [100] * 4
        row = _simulate(DATES[:4], "A", "B", stable, stable, [4, 0, 2, 2], 1, 10)
        self.assertEqual(row["curve"], [100] * 4)
        self.assertEqual(row["count"], 0)
        self.assertIsNone(row["win"])


if __name__ == "__main__":
    unittest.main()
