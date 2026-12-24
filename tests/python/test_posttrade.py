"""Dependency-free delivery, hypothetical entitlement and audit checks."""
from copy import deepcopy
import json
import unittest

from edgedesk.settlement import posttrade as pt


class PostTradeTests(unittest.TestCase):
    def test_fictional_close_leaves_source_and_earlier_snapshot_distinct(self):
        sample = json.loads(json.dumps(pt.example()))
        self.assertEqual(sample, pt.example())
        self.assertTrue(sample["audit"]["ok"])
        s = sample["summary"]
        self.assertEqual([f["status"] for f in sample["fills"]], ["PENDING", "DUE", "SETTLED"])
        self.assertEqual((s["settled_cash"], s["payable"], s["receivable"]), (8480000, 855000, 459600))
        self.assertEqual(s["cash"], s["settled_cash"] + s["receivable"] - s["payable"])
        self.assertEqual((s["realized"], s["unrealized"]), (3600, 8400))
        first = sample["events"][0]
        self.assertEqual(first["snapshot"]["equity"], first["snapshot"]["initial"])
        self.assertEqual(first["snapshot"]["realized"], 0)
        self.assertEqual(first["revision"], 1)

    def test_next_simulated_business_day(self):
        self.assertEqual(pt.due("2025-02-14", []), "2025-02-17")
        self.assertEqual(pt.due("2025-02-14", ["2025-02-17","2025-02-18"]), "2025-02-19")
        self.assertEqual(pt.due("2024-02-28", []), "2024-02-29")
        for value in (None,"20250215","2025-02-29","2025-04-31","9999-12-31"):
            with self.assertRaises(ValueError):
                pt.iso(value)

    def test_normalized_template_and_statement_discrepancies(self):
        sample = pt.example()
        csv_text = sample["statement_template"]
        record, result = pt.change(sample, "statement", dict(csv_text=csv_text))
        self.assertTrue(result["ok"])
        self.assertEqual(record["mismatches"], 0)
        self.assertNotIn("csv_text", record)
        changed = csv_text.replace("RELIANCE,10", "RELIANCE,11").replace("84800.00", "84800.01")
        record, result = pt.change(sample, "statement", dict(csv_text=changed))
        self.assertEqual(record["mismatches"], 2)
        self.assertEqual(result["differences"][0]["delta_paise"], 1)
        self.assertEqual(result["differences"][1]["delta_qty"], 1)

    def test_only_due_fills_in_batch_and_no_entitlement_on_unsettled_inventory(self):
        sample = pt.example()
        copy = deepcopy(sample)
        event, statement = pt.change(sample, "settle", {})
        self.assertEqual(event["batch"], [dict(id="3-2", trade_date="2025-02-14", due_date="2025-02-17",
                                               symbol="RELIANCE", side="SELL", qty=3, amount=459600)])
        self.assertIsNone(statement)
        for sym in ("INFY", "RELIANCE", "NONEXISTENT"):
            with self.assertRaises(ValueError):
                pt.change(sample, "action", dict(kind="DIVIDEND", symbol=sym, amount=20))
        with self.assertRaises(ValueError):
            pt.change(sample, "calendar", dict(holidays=["2025-02-14"]))
        self.assertEqual(sample, copy)

    def test_independent_cost_rounding_and_final_sale(self):
        p = dict(settled_qty=0, settled_cost=0, extra_qty=0)
        self.assertEqual(pt._deliver(p, dict(side="BUY", qty=3, amount=100)), (-100, 0))
        self.assertEqual(pt._deliver(p, dict(side="SELL", qty=1, amount=40)), (40, 7))
        self.assertEqual(pt._deliver(p, dict(side="SELL", qty=2, amount=60)), (60, -7))
        self.assertEqual((p["settled_qty"], p["settled_cost"]), (0, 0))
        with self.assertRaises(ValueError):
            pt._deliver(p, dict(side="SELL", qty=1, amount=14))
        tiny = dict(settled_qty=1, settled_cost=1, extra_qty=1)
        self.assertEqual(pt._deliver(tiny, dict(side="SELL", qty=1, amount=1)), (1, 1))
        self.assertEqual(tiny["settled_cost"], 1)


if __name__ == "__main__":
    unittest.main()
