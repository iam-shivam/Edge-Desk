"""Independent research reconciliation and offline data boundaries."""
from copy import deepcopy
import json
import unittest

from edgedesk.backtesting import study_audit
from edgedesk.backtesting import walkforward


class StudyChecks(unittest.TestCase):
    def setUp(self):
        self.run = deepcopy(study_audit.example())
        self.config = self.run["config"]
        self.report = self.run["report"]
        self.fill = next(x for d in self.report["days"] for leg in d["legs"] for x in leg["executions"])

    def check(self):
        return study_audit.reconcile(self.report, self.config)

    def test_example_only_exports_synthetic_results(self):
        result = self.check()
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["difference"], 0)
        self.assertEqual(len(result["rows"]), 60)
        self.assertEqual(result["pnl"], self.report["summary"]["pnl"])
        self.assertEqual(self.run["report_digest"], walkforward.digest(self.report))
        self.assertEqual(self.run["config"]["source"], "demo")
        for key in ('"sessions":', '"csrf":', '"account":', '"token":'):
            self.assertNotIn(key, json.dumps(self.run))

    def test_modified_price_and_fee(self):
        self.fill["price"] += 3
        self.fill["fee"] += 1
        errors = " ".join(self.check()["errors"])
        self.assertIn("price differs", errors)
        self.assertIn("fee differs", errors)

    def test_duplicate_execution(self):
        leg = next(x for d in self.report["days"] for x in d["legs"] if x["executions"])
        leg["executions"].append(self.fill)
        self.assertIn("duplicate execution", str(self.check()["errors"]))

    def test_mismatched_summary_and_window(self):
        self.report["summary"]["pnl"] -= 100
        self.report["folds"][1]["train_end"] = self.report["folds"][1]["test_start"]
        result = self.check()
        self.assertFalse(result["ok"])
        self.assertEqual(result["difference"], -100)
        self.assertIn("unexpected dates", str(result["errors"]))

    def test_residual_cost_uses_final_price(self):
        leg = next(x for d in self.report["days"] for x in d["legs"] if x["executions"])
        leg["executions"] = [item for item in leg["executions"] if item["side"] == "BUY"]
        leg["close"] = 1
        result = self.check()
        self.assertFalse(result["ok"])
        self.assertGreater(result["residual_qty"], 0)
        self.assertEqual(sum(r["marked"] for r in result["rows"]), result["residual_qty"])


if __name__ == "__main__":
    unittest.main()
