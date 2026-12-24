"""Independent price examples and finite-difference tests for option_math."""

import math
import unittest

from edgedesk.derivatives.option_math import bounds, evaluate, implied_vol


class EuropeanOptionsTests(unittest.TestCase):
    def test_reference_prices(self):
        # Haug's examples as checked in QuantLib's European option suite.
        # https://github.com/lballabio/QuantLib/blob/master/test-suite/europeanoption.cpp#L272-L283
        for args, expected in [
            (("CE", 60, 65, 0.25, 0.08, 0, 0.30), 2.1334),
            (("PE", 100, 95, 0.5, 0.10, 0.05, 0.20), 2.4648),
            (("CE", 19, 19, 0.75, 0.10, 0.10, 0.28), 1.7011),
            (("PE", 19, 19, 0.75, 0.10, 0.10, 0.28), 1.7011),
        ]:
            with self.subTest(args=args):
                self.assertAlmostEqual(evaluate(*args)["price"], expected, delta=1e-4)

    def test_all_greeks_against_central_differences(self):
        for kind in ("CE", "PE"):
            for rate in (0.065, -0.01):
                with self.subTest(kind=kind, rate=rate):
                    inputs = dict(kind=kind, spot=103, strike=100, years=0.4,
                                  rate=rate, dividend=0.025, sigma=0.21)
                    result = evaluate(**inputs)

                    def bump(name, h):
                        return evaluate(**{**inputs, name: inputs[name] + h})["price"]

                    def slope(name, h=1e-5):
                        return (bump(name, h) - bump(name, -h)) / (2 * h)

                    h = 0.005
                    curvature = (bump("spot", h) - 2 * result["price"]
                                 + bump("spot", -h)) / (h * h)
                    self.assertAlmostEqual(result["delta"], slope("spot", h), delta=1e-8)
                    self.assertAlmostEqual(result["gamma"], curvature, delta=1e-8)
                    self.assertAlmostEqual(result["theta"], -slope("years") / 365, delta=1e-9)
                    self.assertAlmostEqual(result["rho"], slope("rate") / 100, delta=1e-9)
                    self.assertAlmostEqual(result["vega"], slope("sigma") / 100, delta=1e-9)

    def test_discounted_parity_and_bounds(self):
        s, k, t, r, q = 24000, 24300, 35 / 365, 0.06, 0.017
        asset, cash = s * math.exp(-q * t), k * math.exp(-r * t)
        self.assertEqual(bounds("CE", s, k, t, r, q), (0, asset))
        self.assertEqual(bounds("PE", s, k, t, r, q), (cash - asset, cash))
        for sigma in (0.001, 0.22, 1, 4, 100):
            call = evaluate("CE", s, k, t, r, q, sigma)
            put = evaluate("PE", s, k, t, r, q, sigma)
            self.assertAlmostEqual(call["price"] - put["price"], asset - cash)
            self.assertAlmostEqual(call["delta"] - put["delta"], math.exp(-q * t))
            self.assertEqual(call["vega"], put["vega"])
            self.assertEqual(call["gamma"], put["gamma"])
            self.assertTrue(0 <= call["price"] <= asset)
            self.assertTrue(cash - asset <= put["price"] <= cash)

    def test_iv_round_trip(self):
        for kind in ("CE", "PE"):
            for s, k, t, r, q, sigma in [
                (100, 100, 1, 0.05, 0, 0.2),
                (95, 100, 1.2, -0.02, 0.01, 0.25),
                (23500, 23600, 1 / 365, 0.065, 0.015, 0.18),
                (100, 100, 1 / (365 * 1440), 0, 0, 0.22),
                (280, 250, 0.5, 0.04, 0, 3.8),
            ]:
                with self.subTest(kind=kind, strike=k, sigma=sigma):
                    price = evaluate(kind, s, k, t, r, q, sigma)["price"]
                    inferred = implied_vol(kind, price, s, k, t, r, q)
                    self.assertAlmostEqual(inferred, sigma, delta=1e-9)

    def test_reject_impossible_and_indeterminate_quotes(self):
        for kind in ("CE", "PE"):
            for s in (90, 110):
                args = (s, 100, 0.4, 0.05, 0.02)
                low, high = bounds(kind, *args)
                for premium in (low - 1, low, math.nextafter(low, high),
                                math.nextafter(high, low), high, high + 1, math.nan):
                    with self.subTest(kind=kind, spot=s, premium=premium):
                        with self.assertRaises(ValueError):
                            implied_vol(kind, premium, *args)

    def test_expiry_and_zero_volatility(self):
        for kind, intrinsic in (("CE", 2), ("PE", 0)):
            args = (102, 100, 0, 0.05, 0.02)
            self.assertEqual(bounds(kind, *args), (intrinsic, intrinsic))
            with self.assertRaises(ValueError):
                evaluate(kind, *args, 0.2)
            with self.assertRaises(ValueError):
                implied_vol(kind, intrinsic, *args)
            with self.assertRaises(ValueError):
                evaluate(kind, 102, 100, 1, 0.05, 0.02, 0)

    def test_invalid_inputs(self):
        inputs = dict(kind="CE", spot=100, strike=100, years=0.25,
                      rate=0.05, dividend=0, sigma=0.2)
        for key, value in [
            ("kind", "call"), ("spot", 0), ("strike", -1), ("years", -1),
            ("rate", math.nan), ("dividend", math.inf), ("sigma", -0.2),
            ("spot", True), ("years", None), ("rate", "0.05"), ("rate", -1e8),
            ("dividend", 1e8), ("sigma", 10**500)
        ]:
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    evaluate(**{**inputs, key: value})


if __name__ == "__main__":
    unittest.main()
