"""Run offline with python -B -m unittest test_vol_models."""

from datetime import date, timedelta
import json
from math import exp, log, sqrt
from random import Random
from statistics import fmean
import unittest

from edgedesk.analytics import quant_lab
from edgedesk.derivatives.vol_models import study


def sample():
    rng = Random(81)
    dates = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(316)]
    prices = [100]
    for i in range(315):
        sigma = 0.003 if (i // 40) % 2 else 0.025
        prices.append(prices[-1] * exp(rng.gauss(0, sigma)))
    return dates, prices


class VolatilityTests(unittest.TestCase):
    def setUp(self):
        self.dates, self.prices = sample()
        self.run_data = study(self.dates, self.prices)
        self.sq = [log(b / a) ** 2 for a, b in zip(self.prices, self.prices[1:])]
        self.models = self.run_data["models"]

    def test_ranges_and_fixed_sample(self):
        data = self.run_data
        self.assertEqual((data["train"], data["test"]), (252, 63))
        self.assertEqual((data["train_start"], data["train_end"]), (self.dates[1], self.dates[252]))
        self.assertEqual((data["test_start"], data["test_end"]), (self.dates[253], self.dates[-1]))
        self.assertEqual(data["dates"], self.dates[253:])
        self.assertEqual(study(["2019-12-31"] + self.dates, [1] + self.prices), data)
        self.assertEqual(set(self.models), {"Historical 20", "EWMA", "GARCH(1,1)"})
        for v, realized in zip(self.sq[252:], data["realized"], strict=True):
            self.assertAlmostEqual(sqrt(v * 252) * 100, realized)

    def test_same_day_and_future_shocks_cannot_change_forecast(self):
        for t in (0, 28, 62):
            altered = self.prices.copy()
            altered[253 + t] *= 1.7
            after = study(self.dates, altered)
            for name, model in self.models.items():
                with self.subTest(t=t, model=name):
                    changed = after["models"][name]
                    self.assertEqual(model["params"], changed["params"])
                    self.assertEqual(model["series"][:t+1], changed["series"][:t+1])
                    before_path = model["series"] + [model["next"]]
                    after_path = changed["series"] + [changed["next"]]
                    self.assertGreater(after_path[t+1], before_path[t+1])

    def test_forecast_equations_and_stationarity(self):
        params = self.models["GARCH(1,1)"]["params"]
        a, b, omega = (params[k] for k in ("alpha", "beta", "omega"))
        self.assertGreater(a, 0)  # This sample exhibits pronounced clustering.
        self.assertGreaterEqual(b, 0)
        self.assertLess(a + b, 1)
        self.assertAlmostEqual(a + b, params["persistence"])
        garch = ewma = fmean(self.sq[:252])
        self.assertAlmostEqual(omega / (1 - a - b), garch)
        for i, v in enumerate(self.sq, 1):
            garch = omega + a * v + b * garch
            ewma = 0.94 * ewma + 0.06 * v
            if i >= 252:
                expected = {"GARCH(1,1)": garch, "EWMA": ewma,
                            "Historical 20": fmean(self.sq[i-20:i])}
                for name, variance in expected.items():
                    model = self.models[name]
                    path = model["series"] + [model["next"]]
                    self.assertAlmostEqual(path[i-252], sqrt(variance * 252) * 100)

    def test_average_qlike_excludes_unobserved_next(self):
        for model in self.models.values():
            variance = [(v / 100)**2 / 252 for v in model["series"]]
            score = fmean(log(h) + v/h for h, v in zip(variance, self.sq[252:], strict=True))
            self.assertAlmostEqual(score, model["qlike"])

    def test_flat_holdout_remains_finite(self):
        flat = self.prices[:253] + [self.prices[252]] * 63
        data = study(self.dates, flat)
        self.assertEqual(data["realized"], [0.0] * 63)
        for model in data["models"].values():
            self.assertGreater(model["next"], 0)
        json.dumps(data, allow_nan=False)

    def test_bad_samples_return_errors(self):
        d, p = self.dates, self.prices
        for dates, prices in ((d, p[:-1]), (d[:-1], p[:-1]), (d, [1]*253 + p[253:]),
                              (d[::-1], p), (d[:-1] + [d[-2]], p), (d[:-1] + ["bad"], p)):
            self.assertIn("error", study(dates, prices))
        for price in (-1.0, 0, True, float("nan"), float("inf"), "100", None):
            self.assertIn("error", study(d, p[:-1] + [price]))


class VolatilityIntegrationTests(unittest.TestCase):
    def setUp(self):
        dates, prices = sample()
        self.bars = [[date.fromisoformat(d), 0, 0, 0, p, 0] for d, p in zip(dates, prices)]

    def test_six_symbols_without_longer_portfolio_window(self):
        series = {s: [row.copy() for row in self.bars] for s in "ABCDEF"}
        series["B"][-1][4] *= 1.1
        series["E"].reverse()
        q = quant_lab.build(series, 10, series)
        self.assertNotIn("portfolio", q)
        self.assertEqual(list(q["vol_models"]), list(series))
        studies = q["vol_models"]
        self.assertEqual(studies["A"], studies["E"])
        self.assertNotEqual(studies["A"]["models"]["EWMA"]["next"],
                            studies["B"]["models"]["EWMA"]["next"])
        self.assertEqual(studies["F"]["test_end"], q["end"])
        json.dumps(q, allow_nan=False)

    def test_too_short_or_missing_common_close(self):
        extra = self.bars[0].copy()
        extra[0] -= timedelta(days=1)
        for a, b in ((self.bars[:-1], self.bars[:-1]),
                     ([extra] + self.bars, [extra] + self.bars[:200] + self.bars[201:])):
            q = quant_lab.build({"A": a, "B": b}, 10, ["A", "B"])
            self.assertNotIn("vol_models", q)
            self.assertTrue(any("Volatility research" in e for e in q["errors"]))

    def test_one_flat_series_does_not_suppress_other_models(self):
        flat = [[row[0], 0, 0, 0, 100, 0] for row in self.bars]
        q = quant_lab.build({"A": self.bars, "B": flat}, 10, ["A", "B"])
        self.assertIn("models", q["vol_models"]["A"])
        self.assertIn("error", q["vol_models"]["B"])
        self.assertTrue(any("Volatility research · B" in e for e in q["errors"]))


if __name__ == "__main__":
    unittest.main()
