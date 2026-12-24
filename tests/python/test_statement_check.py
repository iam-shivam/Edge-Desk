import unittest
from copy import deepcopy
from decimal import localcontext
from edgedesk.paths import EXAMPLES

from edgedesk.trading import paper_seed
from edgedesk.settlement.statement_check import compare

HEADER = "symbol,qty,amount_inr\n"
CASH = "CASH,0,12345.67\n"


class StatementTests(unittest.TestCase):
    def setUp(self):
        self.account = dict(summary=dict(cash=1234567, available=34567, reserved=1200000),
                            positions=[dict(symbol="INFY", qty=3, available=1, cost=345678,
                                            market_value=456789)])

    def test_totals_include_reservations_and_ignore_market_prices(self):
        before = deepcopy(self.account)
        text = "\ufeff" + HEADER + ' infy ,"3",3456.78\n' + CASH
        with localcontext() as ctx:
            ctx.prec = 3
            result = compare(self.account, text.replace("\n", "\r\n"))
        self.assertEqual(result, dict(ok=True, checked=2, differences=[]))
        self.assertEqual(before, self.account)

    def test_deltas_use_exact_paise(self):
        result = compare(self.account, HEADER + "CASH,0,12345.66\nINFY,4,3457.78")
        self.assertFalse(result["ok"])
        cash, stock = result["differences"]
        self.assertEqual((cash["reason"], cash["delta_paise"]), ("Amount mismatch", -1))
        self.assertEqual(stock["reason"], "Quantity and amount mismatch")
        self.assertEqual((stock["delta_qty"], stock["delta_paise"]), (1, 100))
        self.assertEqual((stock["account_paise"], stock["statement_paise"]), (345678, 345778))

    def test_missing_and_unexpected_symbol(self):
        result = compare(self.account, HEADER + CASH + "M&M,1,1.1")
        self.assertEqual(result["checked"], 3)
        missing, extra = result["differences"]
        self.assertEqual(missing["reason"], "Missing from statement")
        self.assertEqual((missing["delta_qty"], missing["delta_paise"]), (-3, -345678))
        self.assertEqual(extra["reason"], "Unexpected position")
        self.assertEqual((extra["symbol"], extra["delta_paise"]), ("M&M", 110))

    def test_cash_only_and_qty_only(self):
        res = compare(dict(summary=dict(cash=0), positions=[]), HEADER + "CASH,0,0")
        self.assertTrue(res["ok"])
        result = compare(self.account, HEADER + CASH + "INFY,1,3456.78")
        self.assertEqual(result["differences"][0]["reason"], "Quantity mismatch")

    def test_bad_rows_are_rejected_without_echoing_user_fields(self):
        for body in ["", "INFY,1,1", "CASH,1,1", "CASH,0,-1", CASH + "cash,0,1",
                     CASH + "INFY,2,1\ninfy,1,1", CASH + "INFY,1", CASH + "\n",
                     CASH + 'INFY,1,"1', CASH + '"INFY\n",1,1', CASH + "INFY,0,10",
                     CASH + "INFY,1,0", CASH + "=PRIVATE,1,10", CASH + "INFY,1.1,2",
                     CASH + "INFY,-2,1", CASH + "INFY,1,10,000.00", CASH + "INFY,2,1e2",
                     CASH + "INFY,1,1.111", CASH + "INFY,1,NaN", CASH + "INFY,1,Inf",
                     CASH + "INFY,1,1\0", CASH + "INFY,1,१२"]:
            with self.subTest(body=body), self.assertRaises(ValueError) as err:
                compare(self.account, HEADER + body)
            self.assertNotIn("PRIVATE", str(err.exception))

    def test_bad_header_and_limits(self):
        rows = "".join(f"S{i},1,1\n" for i in range(100))
        for text in (None, "", CASH, "qty,symbol,amount_inr\n" + CASH, "\ud800",
                     HEADER + CASH + rows, HEADER + CASH + "₹" * 6000):
            with self.assertRaises(ValueError):
                compare(self.account, text)

    def test_fictional_example_matches_saved_preview(self):
        text = (EXAMPLES / "statement.example.csv").read_text(encoding="utf-8")
        self.assertTrue(compare(paper_seed.example()["account"], text)["ok"])
