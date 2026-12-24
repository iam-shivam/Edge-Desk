"""Run offline with python -B -m unittest test_portfolio_lab."""

from datetime import date, timedelta
import json
from math import sqrt
from random import Random
from statistics import stdev
import unittest

from edgedesk.analytics.portfolio_lab import _minimum, optimize


def sample(n=6, days=380):
    rng = Random(81)
    dates = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(days)]
    prices = {}
    for i in reversed(range(n)):
        path = [100]
        for _ in range(days - 1):
            path.append(path[-1] * (1 + rng.gauss(0, .002 * (i+1))))
        prices[f"Stock{i}"] = path
    return dates, prices


class PortfolioTests(unittest.TestCase):
    def test_window_and_constraints(self):
        dates, prices = sample(days=420)
        result = optimize(dates, prices)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["symbols"], list(prices))
        self.assertEqual((result["train_start"], result["train_end"],
                          result["test_start"], result["test_end"]),
                         (dates[-380], dates[-128], dates[-127], dates[-1]))
        self.assertEqual(result["cap"], .35)
        for model in result["models"].values():
            weights = list(model["weights"].values())
            self.assertAlmostEqual(sum(weights), 1)
            self.assertGreaterEqual(min(weights), 0)
            self.assertLessEqual(max(weights), .35 + 1e-12)
            self.assertEqual(len(model["curve"]), 126)
            self.assertAlmostEqual(model["net"], model["curve"][-1] - 100)
        for i, row in enumerate(result["corr"]):
            self.assertAlmostEqual(row[i], 1)
            for j, value in enumerate(row):
                self.assertAlmostEqual(value, result["corr"][j][i])
                self.assertLessEqual(abs(value), 1)
        models = result["models"]
        self.assertAlmostEqual(models["Inverse volatility"]["weights"]["Stock0"], .35)
        self.assertLess(models["Minimum variance"]["est_vol"], models["Equal weight"]["est_vol"])

    def test_no_lookahead_and_no_return_from_execution_gap(self):
        dates, prices = sample()
        before = optimize(dates, prices)
        for path in prices.values():
            path[-127:] = [2 * x for x in path[-127:]]
        self.assertEqual(before, optimize(dates, prices))
        prices["Stock2"][-30:] = [40.0] * 30
        after = optimize(dates, prices)
        self.assertEqual(before["corr"], after["corr"])
        for name, model in before["models"].items():
            other = after["models"][name]
            self.assertEqual(model["weights"], other["weights"])
            self.assertEqual(model["est_vol"], other["est_vol"])
            self.assertEqual(model["curve"][:-30], other["curve"][:-30])
        self.assertNotEqual(before["models"]["Equal weight"]["net"],
                            after["models"]["Equal weight"]["net"])

    def test_buy_and_hold_costs_and_risk(self):
        dates, prices = sample(n=2)
        # One holding doubles and then halves. A daily rebalanced strategy
        # would finish above 100. Buy and hold returns to 100 before fees.
        prices["Stock0"][-127:] = [100, 200] + [100] * 125
        prices["Stock1"][-127:] = [100] * 127
        benchmark = optimize(dates, prices, 20)["models"]["Equal weight"]
        self.assertAlmostEqual(benchmark["curve"][0], 150 / 1.001)
        self.assertAlmostEqual(benchmark["net"], 100 * (.999 / 1.001 - 1))
        self.assertAlmostEqual(benchmark["dd"], 100 * (1 - .999 / 1.5))
        expected = stdev([.5, -1 / 3] + [0] * 124) * sqrt(252) * 100
        self.assertAlmostEqual(benchmark["vol"], expected)
        no_cost = optimize(dates, prices, 0)["models"]["Equal weight"]
        self.assertAlmostEqual(no_cost["net"], 0)
        self.assertAlmostEqual(no_cost["vol"], expected)

    def test_singular_training_and_annualization(self):
        dates, prices = sample(n=4)
        path = prices["Stock0"]
        same = {name: path for name in prices}
        result = optimize(dates, same, 0)
        training = [path[i] / path[i-1] - 1 for i in range(1, 253)]
        for model in result["models"].values():
            self.assertAlmostEqual(model["est_vol"], stdev(training) * sqrt(252) * 100)
            for w in model["weights"].values():
                self.assertAlmostEqual(w, .25)

    def test_solver_known_interior_and_capped_optima(self):
        cov = [[1, 0], [0, 4]]
        self.assertAlmostEqual(_minimum(cov, .9)[0], .8)
        self.assertAlmostEqual(_minimum(cov, .65)[0], .65)
        # A redundant high-risk asset can have zero allocation.
        self.assertAlmostEqual(_minimum([[1, 2], [2, 5]], 1)[1], 0)

    def test_no_feasible_marginal_improvement(self):
        # Diagonal specific risks plus one common risk factor.
        factor = [.9, .7, .5, .3, .8, .4]
        cov = [[x * y + (.25 if i == j else 0) for j, y in enumerate(factor)]
               for i, x in enumerate(factor)]
        weights = _minimum(cov, .35)
        marginal = [sum(a * b for a, b in zip(row, weights)) for row in cov]
        donors = [m for m, w in zip(marginal, weights) if w > 1e-8]
        recipients = [m for m, w in zip(marginal, weights) if w < .35 - 1e-8]
        self.assertLessEqual(max(donors) - min(recipients), 1e-9)

    def test_invalid_data(self):
        dates, prices = sample()
        for invalid in (None, {}, {"Only": [100] * 380},
                        dict(prices, A=[100] * 379), dict(prices, A=[100] * 380)):
            self.assertIn("error", optimize(dates, invalid))
        for bad in (float("nan"), float("inf"), -1, None, "", 10000):
            self.assertIn("error", optimize(dates, prices, bad))
        self.assertIn("error", optimize(*sample(days=379)))
        self.assertIn("error", optimize(dates[::-1], prices))
        self.assertIn("error", optimize(dates[:-1] + [dates[-2]], prices))
        self.assertIn("error", optimize(dates[:-1] + ["invalid"], prices))
        for bad in (float("nan"), float("inf"), -1, 0, None):
            prices["Stock2"][-1] = bad
            self.assertIn("error", optimize(dates, prices))


if __name__ == "__main__":
    unittest.main()
