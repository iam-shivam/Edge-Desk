"""Offline tests for the analytics boundary, including the normalized Monetry feed."""
import json
from edgedesk.paths import EXAMPLES
import unittest
from unittest.mock import patch

from edgedesk.derivatives import derivatives as d
from edgedesk.market import options_flow
from edgedesk.web import terminal


def parse(rows, **kwargs):
    args = dict(symbol="NIFTY", as_of="2026-01-06T15:30", rate=6., dividend=1.2,
                spot=25000., csv_text="expiry,strike,ce_ltp,pe_ltp\n" + rows)
    return d.from_csv(**(args | kwargs))


class ChainTests(unittest.TestCase):
    def test_scenarios_and_csv_fixture(self):
        demos = d.examples()
        self.assertEqual(set(demos), {"NIFTY", "BANKNIFTY"})
        json.dumps(demos, allow_nan=False)
        for snap in demos.values():
            self.assertTrue(snap["simulated"])
            self.assertEqual([c["days"] for c in snap["chains"]], [7, 14, 28, 56, 84])
            for chain in snap["chains"]:
                self.assertEqual(len(chain["rows"]), 17)
                for r in chain["rows"]:
                    for kind in ["ce", "pe"]:
                        leg = r[kind]
                        self.assertGreater(leg["iv"], 0)
                        self.assertAlmostEqual(leg["price"], leg["premium"], places=7)
        content = (EXAMPLES / "chain.example.csv").read_text(encoding="utf8")
        sample = parse("", csv_text="\ufeff" + content)
        self.assertEqual(sample["chains"][0]["rows"], demos["NIFTY"]["chains"][0]["rows"][4:13])
        self.assertEqual(len(sample["chains"]), 3)

    def test_market_snapshot_only_uses_fetched_premiums(self):
        flow = options_flow._parse("NIFTY", dict(symbol="NIFTY", ok=True, expiry="13JAN2026",
            spot=25000, rows=[dict(strike=25000, ce_ltp=218.21, pe_ltp=0, ce_iv=95, ce_oi=1100),
                              dict(strike=25100, pe_oi=1800, ce_oi=2300)]))
        flow["fetched"] = "2026-01-06T10:00:00+00:00"
        with patch.object(options_flow, "snapshot", side_effect=[flow, {"ok":False}]):
            result = terminal.option_data()
        self.assertNotIn("analytics", result["BANKNIFTY"])
        snap = result["NIFTY"]["analytics"]
        self.assertFalse(snap["simulated"])
        self.assertEqual(snap["as_of"], "2026-01-06T15:30:00+05:30")
        chain, = snap["chains"]
        self.assertEqual(chain["days"], 7)
        row, = chain["rows"]
        self.assertAlmostEqual(row["ce"]["iv"], 14.962, places=3)
        self.assertIsNone(row["pe"])

    def test_unavailable_chain_does_not_break_flow_or_generate_spare_quotes(self):
        for flow in [options_flow.demo(), {"ok":False}, dict(ok=True, fetched="2026-01-13T15:30:00+05:30",
                expiry="13JAN2026", symbol="NIFTY", spot=25000, rows=[dict(strike=25000, ce_ltp=200)])]:
            with self.assertRaises(ValueError):
                d.from_flow(flow)
        with patch.object(options_flow, "snapshot", side_effect=[flow, {"ok":False}]):
            result = terminal.option_data()["NIFTY"]
        self.assertIn("analytics_error", result)
        self.assertNotIn("analytics", result)
        self.assertTrue(result["ok"])

    def test_failed_inversion_and_missing_are_distinct(self):
        result = parse("2026-01-20,25000,,185\n2026-01-13,23500,1,3\n2026-01-13,23400,1700,")
        a, b = result["chains"]
        self.assertLess(a["expiry"], b["expiry"])
        self.assertEqual(a["rows"][0]["strike"], 23400)
        invalid = a["rows"][1]["ce"]
        self.assertEqual(invalid["premium"], 1)
        self.assertIsNone(invalid["iv"])
        self.assertIn("error", invalid)
        self.assertGreater(a["rows"][1]["pe"]["iv"], 0)
        self.assertIsNone(b["rows"][0]["ce"])

    def test_cutoff_ist_and_fractional_day(self):
        row = "2026-01-06,25000,15,10"
        days = parse(row, as_of="2026-01-06T15:29:00")["chains"][0]["days"]
        self.assertAlmostEqual(days, 1/1440)
        for when in ["2026-01-06T15:30", "2026-01-07T09:15", "2026-01-05T09:15Z",
                     "2026-01-06", "2026-02-30T10:50"]:
            with self.assertRaises(ValueError):
                parse(row, as_of=when)

    def test_input_integrity_and_limits(self):
        row = "2026-01-13,25000,210,205"
        bad = ["", "2026-02-30,1,2,3", "2026-01-13,,,", "2026-01-13,25,,", row+"\n"+row,
               "2026-01-13,NaN,2,3", row+",oops", "2026-01-13,1,-5,0", "2026-01-13,1,inf,0",
               "x"*65536, "\n".join(f"2026-01-13,{k+25000},2,3" for k in range(401)),
               "\n".join(f"2026-02-{k:02},25000,2,3" for k in range(1,26))]
        for text in bad:
            with self.assertRaises(ValueError):
                parse(text)
        for change in [{"symbol":"UNKNOWN"}, {"rate":float("nan")}, {"spot":0}, {"spot":True},
                       {"dividend":-100}, {"csv_text":"date,strike,c,p\n"+row}]:
            with self.assertRaises(ValueError):
                parse(row, **change)


if __name__ == "__main__":
    unittest.main()
