"""Offline checks for seeded, shared-day portfolio return scenarios."""
import json
import unittest

from edgedesk.analytics.risk_paths import _histogram, _tail_loss, simulate


class RiskPathTests(unittest.TestCase):
    def test_decline_compounds_from_initial_peak(self):
        result = simulate({"X": [100, 90, 81]}, {"X": 1}, paths=21, horizon=3, block=2)
        self.assertEqual(result["fan"][0], [0, 100, 100, 100])
        self.assertEqual(result["fan"][-1], [3, 72.9, 72.9, 72.9])
        for key in ("p05", "p50", "p95"):
            self.assertEqual(result[key], -27.1)
        self.assertEqual(result["dd95"], 27.1)
        self.assertEqual(result["es95"], 27.1)
        self.assertEqual(result["loss_prob"], 100)
        self.assertEqual(result["histogram"], [[-27.1, -27.1, 21]])

    def test_full_block_order_and_partial_last_block(self):
        # +20%, -25%, +20%. First 2 days of the next block repeat in order.
        result = simulate({"X": [100, 120, 90, 108]}, {"X": 1}, paths=1, horizon=5, block=3)
        self.assertEqual([row[2] for row in result["fan"]], [100, 120, 90, 108, 129.6, 97.2])
        self.assertEqual(result["dd95"], 25)
        self.assertEqual(result["history_days"], 3)

    def test_opposing_moves_cancel_only_when_dates_are_shared(self):
        prices = {"A": [100, 110, 99, 108.9], "B": [100, 90, 99, 89.1]}
        balanced = simulate(prices, {"A": 0.5, "B": 0.5}, paths=80, block=1)
        concentrated = simulate(prices, {"A": 1, "B": 0}, paths=80, block=1)
        self.assertGreater(concentrated["dd95"], 0)
        self.assertGreater(concentrated["p95"], concentrated["p05"])
        for key in ("p05", "p50", "p95", "es95", "dd95", "loss_prob"):
            self.assertEqual(balanced[key], 0)

    def test_no_foreknowledge_with_fixed_history(self):
        # With a single available block, later moves cannot change earlier marks.
        for last in (1, 1000):
            result = simulate({"A": [100, 101, 102, last]}, {"A": 1},
                              block=3, horizon=2, paths=10)
            self.assertEqual(result["p50"], 2)
            self.assertEqual(result["dd95"], 0)
            self.assertEqual(result["es95"], 0)

    def test_reproducible_json_and_horizon_prefix(self):
        prices = {"A": [100, 99, 103, 100, 104, 111, 92, 107]}
        kwargs = dict(prices=prices, weights={"A": 1}, paths=107, seed=350)
        result = simulate(**kwargs)
        self.assertEqual(result, simulate(**kwargs))
        self.assertEqual(result["fan"][:22], simulate(**kwargs, horizon=21)["fan"])
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertEqual(sum(row[2] for row in result["histogram"]), 107)
        self.assertTrue(0 <= result["loss_prob"] <= 100)
        self.assertTrue(0 <= result["dd95"] <= 100)
        self.assertTrue(0 <= result["es95"] <= 100)
        for i, (day, low, median, high) in enumerate(result["fan"]):
            self.assertEqual(day, i)
            self.assertTrue(0 <= low <= median <= high)
        for mark, key in zip(result["fan"][-1][1:], ("p05", "p50", "p95")):
            self.assertAlmostEqual(mark - 100, result[key], places=5)

    def test_tail_mass_and_bucket_boundaries(self):
        self.assertAlmostEqual(_tail_loss([-30, -15] + [0] * 28), 25)
        self.assertEqual(_tail_loss([5, 10]), 0)
        self.assertEqual(_histogram([-5, 0, 1, 5], bins=2), [[-5, 0, 1], [0, 5, 3]])

    def test_invalid_inputs(self):
        valid = {"X": [1, 2, 3]}
        for prices, weights in [
            ({}, {}), (valid, {"Y": 1}), (valid, {"X": 0.99}),
            (valid, {"X": float("nan")}), (valid, {"X": True}),
            ({"X": [1, 2], "Y": [1, 2, 3]}, {"X": 0.5, "Y": 0.5}),
            ({"X": [1, 2], "Y": [1, 2]}, {"X": 1.1, "Y": -0.1}),
            *[({"X": [1, bad]}, {"X": 1}) for bad in
              (0, -1, float("inf"), float("nan"), True, "1", None)],
        ]:
            with self.subTest(prices=prices, weights=weights), self.assertRaises(ValueError):
                simulate(prices, weights, block=1)
        for options in ({"block": 3}, {"block": 0}, {"paths": -1}, {"seed": 1.5},
                        {"horizon": True}, {"horizon": 0}, {"paths": 1000000}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                simulate(valid, {"X": 1}, **{"block": 1, **options})


if __name__ == "__main__":
    unittest.main()
