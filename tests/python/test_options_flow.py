"""Offline tests for the read-only loopback options adapter."""
import json
import unittest
from unittest.mock import patch

from edgedesk.market import options_flow as flow


class OptionFlowTests(unittest.TestCase):
    def setUp(self):
        self.chain = {
            "symbol": "NIFTY", "spot": 109, "ok": True, "expiry": "28DEC2026",
            "rows": [
                {"strike": 100, "ce_oi": 100, "pe_oi": 20, "ce_iv": 12.5,
                 "ce_ltp": 11, "ce_oi_chg": 5, "ce_ltp_chg": -3},
                {"strike": 110, "ce_oi": 10, "pe_oi": 40},
                {"strike": 120, "ce_oi": 10, "pe_oi": 10},
            ],
            "max_pain": 110,
        }

    def test_recomputes_settlement_payout(self):
        result = flow._parse("NIFTY", self.chain)
        self.assertTrue(result["ok"])
        self.assertEqual(result["pcr"], round(70 / 120, 3))
        # Payouts at 100, 110, 120 are 600, 1100 and 2100.
        self.assertEqual(result["maxpain"], 100)
        self.assertEqual(result["rows"][0]["ce_flow"], "Short buildup")
        self.assertEqual(result["rows"][0]["ce_iv"], 12.5)
        self.assertIsNone(result["rows"][1]["ce_iv"])

    def test_missing_quotes_and_bad_numbers(self):
        self.chain["rows"][0].update(ce_oi=0, ce_ltp=0, ce_iv=float("nan"))
        self.chain["rows"][1].update(pe_oi=-10)
        result = flow._parse("NIFTY", self.chain)
        self.assertIsNone(result["pcr"])
        self.assertIsNone(result["maxpain"])
        self.assertIsNone(result["rows"][0]["ce_oi"])
        self.assertEqual(result["rows"][0]["ce_flow"], "—")
        json.dumps(result, allow_nan=False)

    @patch("edgedesk.market.options_flow.http.client.HTTPConnection")
    def test_monetry_interface(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(self.chain).encode()
        self.assertTrue(flow.snapshot("nifty")["ok"])
        connection.return_value.request.assert_called_once_with("GET", "/api/angel/flow?symbol=NIFTY")
        response.status = 302
        self.assertFalse(flow.snapshot()["ok"])

    @patch("edgedesk.market.options_flow._fetch", side_effect=ConnectionRefusedError)
    def test_no_demo_fallback_or_arbitrary_queries(self, fetch):
        self.assertEqual(flow.snapshot("FOO&bar=x")["rows"], [])
        fetch.assert_not_called()
        self.assertEqual(flow.snapshot()["rows"], [])
        self.assertFalse(flow._parse("BANKNIFTY", self.chain)["ok"])

    def test_demo(self):
        for symbol in flow.SYMBOLS:
            result = flow.demo(symbol)
            self.assertEqual(result["source"], "Synthetic demo")
            self.assertEqual(len(result["rows"]), 13)
            self.assertGreater(result["pcr"], 0)
            self.assertIsNotNone(result["maxpain"])
            json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
