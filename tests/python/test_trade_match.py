"""Paper fill matching and the explicit tradebook CSV contract."""
import copy
import json
import unittest

from edgedesk.settlement import charges, trade_match as match


DAY = "2026-06-18"
HEADER = ",".join(match.HEADER) + "\n"
ROW = DAY + ",2-1,1,M&M,BUY,2,104.21,0.05\n"


def fill(ref, price, qty=2, order=1):
    return dict(trade_date=DAY, id=ref, order_id=order, symbol="M&M", side="BUY",
                qty=qty, price=price, amount=qty * price)


class TradebookCSVTests(unittest.TestCase):
    def test_canonical_rows_preserve_duplicates_and_blank_fees(self):
        other = DAY + ",,ORD-9,nifty-bees,sell,002,5,\n"
        original = match.parse(HEADER + other + ROW + ROW, DAY)
        revised = match.parse("\ufeff" + (HEADER + 2 * ROW.replace(
            "BUY,2", '"buy", 02 ') + other.replace("5,", "5.00,")).replace("\n", "\r\n"), DAY)
        self.assertEqual(original, revised)
        self.assertEqual(len(original), 3)
        self.assertEqual(original[0], original[1])
        self.assertEqual(original[0]["price"], 10421)
        self.assertEqual(original[0]["charges"], 5)
        self.assertEqual(original[2]["symbol"], "NIFTY-BEES")
        self.assertIsNone(original[2]["charges"])

    def test_reject_invalid_dates_and_cells(self):
        for day in (None, "20260618", "2026-02-30", "2026-6-18"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                match.parse(HEADER, day)
        cells = ROW.strip().split(",")
        invalid = (("2026-06-19", ""), ("=NOW()", "@sum", "-2", "x" * 65),
                   ("+1", "", "A\x00B"), ("-ABC", "=SUM", "A BC", "ß"),
                   ("", "SHORT", "ſell"), ("-1", "0", "1.5", "1" * 11),
                   ("0", "0.00", "2e5", "NaN", "1.234", "1.", ""),
                   ("-1", "1.005", "=2"))
        for index, values in enumerate(invalid):
            for value in values:
                with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                    row = cells.copy()
                    row[index] = value
                    match.parse(HEADER + ",".join(row), DAY)

    def test_bounds_and_malformed_files(self):
        for text in (None, "", HEADER + "\n", HEADER.replace("qty", "quantity") + ROW,
                     HEADER + ROW.replace("2,104.21", "10,9999999999999.99"),
                     HEADER + ROW.strip() + ",", HEADER + ROW.replace("M&M", '"M\n&M"'),
                     HEADER + '"', HEADER + "\ud800", "₹" * (match.MAX_BYTES // 3 + 1),
                     HEADER + ROW * (match.MAX_ROWS + 1)):
            with self.assertRaises(ValueError):
                match.parse(text, DAY)
        self.assertEqual(len(match.parse(HEADER + ROW * match.MAX_ROWS, DAY)), match.MAX_ROWS)

    def test_export_validates_paper_book_and_fee_alignment(self):
        book = fill("2-1", 10421)
        fee = dict(id="2-1", total=5)
        self.assertEqual(match.export([book], {"lines": [fee]}), HEADER + ROW)
        for fills, lines in (([book], []), ([], [fee]), ([book, book], [fee]),
                             ([book], [fee, fee]), ([book], [dict(fee, total=-1)]),
                             ([dict(book, id="-X")], [dict(fee, id="-X")]),
                             ([dict(book, symbol="=SUM")], [fee]),
                             ([dict(book, order_id="+1")], [fee])):
            with self.assertRaises(ValueError):
                match.export(fills, dict(lines=lines))


class ExecutionMatchingTests(unittest.TestCase):
    def setUp(self):
        self.fills = [fill("2-1", 10421), fill("3-1", 10320)]
        self.fees = dict(lines=[dict(id="3-1", total=8), dict(id="2-1", total=5)])
        self.rows = match.parse(match.export(self.fills, self.fees), DAY)

    def compare(self, rows):
        original = copy.deepcopy((self.fills, rows, self.fees))
        report = match.compare(self.fills, rows, self.fees)
        self.assertEqual(original, (self.fills, rows, self.fees))
        self.assertEqual(json.loads(json.dumps(report)), report)
        lines = report["lines"]
        # Missing and unpairable rows still leave a complete audit trail.
        self.assertCountEqual([line["reported"] for line in lines if line["reported"]], rows)
        self.assertCountEqual([line["expected"]["execution_id"] for line in lines
                               if line["expected"]], [f["id"] for f in self.fills])
        self.assertEqual(report, match.compare(self.fills[::-1], rows[::-1], self.fees))
        return report

    def test_charge_engine_round_trip_and_no_activity(self):
        settings = next(iter(charges.presets().values()))
        for fills in ([], self.fills):
            report = charges.calculate(fills, settings)
            rows = match.parse(match.export(fills, report), DAY)
            result = match.compare(fills, rows, report)
            self.assertEqual(result["summary"]["matched"], len(fills))
            self.assertEqual(result["summary"]["exceptions"], 0)
            self.assertEqual(result["summary"]["charges_checked"], len(fills))

    def test_offsetting_price_breaks_are_not_netted(self):
        left, right = self.rows
        rows = [dict(left, price=left["price"] - 50), dict(right, price=right["price"] + 50)]
        report = self.compare(rows)
        self.assertEqual(report["summary"]["exceptions"], 2)
        self.assertEqual([line["issues"] for line in report["lines"]], [["price"], ["price"]])

    def test_execution_id_precedes_order_and_checks_all_fields(self):
        left, right = self.rows
        rows = [dict(left, order_id="2", symbol="OTHER", qty=7, price=9, side="SELL",
                     charges=0), dict(right, charges=None)]
        report = self.compare(rows)
        self.assertEqual(report["lines"][0]["issues"],
                         ["order_id", "symbol", "side", "qty", "price", "charges"])
        self.assertEqual(report["summary"]["matched"], 1)
        self.assertEqual(report["summary"]["charges_omitted"], 1)

    def test_duplicate_missing_unexpected_and_wrong_day(self):
        left, right = self.rows
        report = self.compare([left, left, dict(right, execution_id="wrong")])
        self.assertEqual(report["summary"]["matched"], 0)
        self.assertCountEqual([line["issues"] for line in report["lines"]],
                              [["duplicate"], ["duplicate"], ["unexpected"], ["missing"]])
        with self.assertRaises(ValueError):
            match.compare(self.fills, [dict(left, trade_date="2026-06-19")], self.fees)

    def test_unreferenced_partials_match_individually_and_check_fees(self):
        rows = [dict(row, execution_id="") for row in self.rows]
        self.assertEqual(self.compare(rows)["summary"]["matched"], 2)
        rows[0]["charges"] += 1
        report = self.compare(rows)
        self.assertEqual(report["summary"]["matched"], 1)
        exception = next(line for line in report["lines"] if line["issues"])
        self.assertEqual(exception["match_by"], "order_id")
        self.assertEqual(exception["issues"], ["charges"])
        rows[0]["price"] += 1
        report = self.compare([rows[0], self.rows[1]])
        self.assertEqual(report["lines"][-1]["issues"], ["price", "charges"])

    def test_combined_and_indistinguishable_partials_require_review(self):
        combined = dict(self.rows[0], execution_id="", qty=4, price=10371)
        report = self.compare([combined])
        self.assertTrue(all("ambiguous" in line["issues"] for line in report["lines"]))
        self.fills[1] = fill("3-1", self.fills[0]["price"])
        same = dict(self.rows[0], execution_id="")
        report = self.compare([same, dict(same, charges=8)])
        self.assertEqual(report["summary"]["matched"], 0)
        self.assertTrue(all("ambiguous" in line["issues"] for line in report["lines"]))
        # An explicit ID narrows the remaining unreferenced row to one fill.
        report = self.compare([self.rows[0], dict(same, charges=8)])
        self.assertEqual(report["summary"]["matched"], 2)


if __name__ == "__main__":
    unittest.main()
