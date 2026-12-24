"""Exercise gross valuations against replayed paper orders and real delivery logic."""
from copy import deepcopy
import json
import unittest

from edgedesk.settlement import portfolio_nav, posttrade
from edgedesk.trading import oms_core, paper_seed


DAY1, DAY2, DAY3, DAY4 = "2025-02-17", "2025-02-18", "2025-02-19", "2025-02-20"
calculate = portfolio_nav.calculate


class PortfolioNavTests(unittest.TestCase):
    def setUp(self):
        command = dict(action="open", cash=1_000_000, quotes={"INFY":10_000})
        at = DAY1 + "T09:00:00+05:30"
        self.state = paper_seed.initialize(command, at)
        self.commands = [dict(command=command, revision=0, at=at)]
        self.journal = [dict(item, revision=0) for item in self.state["journal"]]
        self.events = []
        self.order(DAY1, "BUY", 100)

    def order(self, day, side, qty, price=None):
        actions = []
        if price:
            actions.append(dict(action="tick", symbol="INFY", price=price, volume=1000))
        actions.append(dict(action="order", symbol="INFY", side=side, kind="MARKET", qty=qty))
        for command in actions:
            at = day + "T10:00:00+05:30"
            n, revision = len(self.state["journal"]), len(self.commands)
            receipt = oms_core.apply(self.state, command, at)
            self.commands.append(dict(command=command, revision=revision, at=at,
                                      receipt=receipt, accepted=True))
            self.journal.extend(dict(e, revision=revision) for e in self.state["journal"][n:])

    def book(self, day):
        row = dict(revision=len(self.commands)-1, snapshot=self.state)
        paper = posttrade.replay(row, self.commands, self.journal, oms_core.apply)
        result = posttrade.report(paper, "demo", day, self.events)
        self.assertTrue(result["audit"]["ok"], result["audit"]["errors"])
        return result

    def post(self, day, operation, **params):
        event, _ = posttrade.change(self.book(day), operation, params)
        self.events.append(event)

    def test_pending_positions_and_settlement_leave_nav_unchanged(self):
        first = calculate(self.book(DAY1), self.state["quotes"], [])
        self.assertEqual((first["nav"], first["payable"], first["net_cash"]), (1_000_000, 1_000_000, 0))
        self.assertEqual(first["performance"]["index"], 100)
        self.post(DAY2, "settle")
        settled = calculate(self.book(DAY2), self.state["quotes"], [], history=[first])
        self.assertEqual(settled["nav"], first["nav"])
        self.assertEqual(settled["performance"]["pnl"], 0)
        self.assertEqual(settled["positions"][0]["mark_source"], "simulated")
        self.assertTrue(settled["warnings"])
        self.order(DAY2, "SELL", 100, 10_200)
        sold = calculate(self.book(DAY2), {}, [], history=[first])
        self.assertEqual((sold["market_value"], sold["receivable"], sold["realized"]), (0, 1_020_000, 20_000))
        self.assertEqual(sold["positions"][0]["pending_qty"], -100)
        self.assertEqual(sold["performance"]["attribution"][0]["contribution_pct"], 2)
        self.post(DAY3, "settle")
        self.assertEqual(calculate(self.book(DAY3), {}, [])["nav"], sold["nav"])

    def test_dividend_moves_from_receivable_to_cash_after_partial_exit_once(self):
        self.post(DAY2, "settle")
        right = dict(symbol="INFY", reference="DIV2025", kind="DIVIDEND", record_date=DAY2,
                     payment_date=DAY4, cash_delta=50_000, status="frozen")
        accrued = calculate(self.book(DAY2), self.state["quotes"], [right])
        self.assertEqual((accrued["nav"], accrued["dividends"], accrued["income"]), (1_050_000, 0, 50_000))
        self.order(DAY3, "SELL", 40)
        partial = calculate(self.book(DAY3), self.state["quotes"], [dict(right,status="approved")],
                            history=[accrued])
        self.assertEqual(partial["dividend_receivable"], 50_000)
        self.assertEqual(partial["performance"]["income"], 0)
        self.post(DAY4, "settle")
        self.events.append(dict(kind="DIVIDEND", symbol="INFY", amount=500, eligible_qty=100,
                                cash_delta=50_000, reference="DIV2025", as_of=DAY4, version=3, revision=2))
        for status in ("paid", "approved"):
            paid = calculate(self.book(DAY4), self.state["quotes"], [dict(right, status=status)],
                             history=[accrued, partial])
            self.assertEqual((paid["nav"], paid["dividends"], paid["dividend_receivable"]),
                             (1_050_000, 50_000, 0))
            self.assertEqual(paid["performance"]["pnl"], 0)
            self.assertEqual(paid["performance"]["total_return_pct"], 5)

    def test_unlinked_dividend_on_same_day_cannot_be_recognized_twice(self):
        self.post(DAY2, "settle")
        self.post(DAY2, "action", symbol="INFY", kind="DIVIDEND", amount=500)
        pending = dict(symbol="INFY", reference="DIV2025", kind="DIVIDEND", record_date=DAY2,
                       payment_date=DAY2, cash_delta=50_000, status="frozen")
        snapshot = calculate(self.book(DAY2), self.state["quotes"], [pending])
        self.assertFalse(snapshot["complete"])
        self.assertEqual(snapshot["income"], 50_000)
        self.assertEqual(snapshot["dividend_receivable"], 0)
        self.assertIsNone(snapshot["nav"])

    def test_unconfirmed_or_future_entitlements_are_excluded(self):
        right = dict(symbol="INFY", kind="DIVIDEND", record_date=DAY2,
                     payment_date=DAY3, cash_delta=50_000, status="approved")
        self.assertEqual(calculate(self.book(DAY1), self.state["quotes"], [right])["income"], 0)
        for status in ("scheduled", "ineligible", "cancelled", "review"):
            result = calculate(self.book(DAY2), self.state["quotes"], [dict(right, status=status)])
            self.assertEqual(result["income"], 0)

    def test_share_action_requires_posting_and_adjusted_mark(self):
        self.post(DAY2, "settle")
        right = dict(symbol="INFY", kind="BONUS", record_date=DAY2, status="frozen")
        preview = calculate(self.book(DAY2), {}, [right], {"INFY":5000})
        self.assertFalse(preview["complete"])
        self.assertIsNone(preview["nav"])
        self.post(DAY2, "action", symbol="INFY", kind="BONUS", numerator=1, denominator=1)
        result = calculate(self.book(DAY2), self.state["quotes"], [])
        self.assertFalse(result["complete"])
        self.assertEqual(result["positions"][0]["mark_source"], "adjusted_required")
        adjusted = calculate(self.book(DAY2), {}, [], {"INFY":5000})
        self.assertEqual(adjusted["positions"][0]["qty"], 200)
        self.assertEqual((adjusted["cost"], adjusted["nav"], adjusted["pnl"]), (1_000_000, 1_000_000, 0))
        self.order(DAY3, "SELL", 10, 6_000)
        sale = calculate(self.book(DAY3), {}, [], {"INFY":6000}, [adjusted])
        self.assertEqual((sale["cost"], sale["realized"], sale["unrealized"]), (950_000, 10_000, 190_000))
        self.assertEqual(sale["performance"]["pnl"], 200_000)

    def test_adjustments_excluded_and_subperiod_returns_linked_with_drawdown(self):
        self.post(DAY2, "settle")
        self.post(DAY2, "adjust", amount=100_000, reason="External cash")
        high = calculate(self.book(DAY2), {}, [], {"INFY":11000})
        self.assertEqual((high["nav"], high["performance"]["flow"]), (1_200_000, 100_000))
        self.assertEqual(high["performance"]["return_pct"], 10)
        self.post(DAY3, "adjust", amount=-100_000, reason="Returned cash")
        low = calculate(self.book(DAY3), {}, [], {"INFY":9800}, [high])
        p = low["performance"]
        self.assertEqual((p["pnl"], p["flow"], p["return_pct"]), (-120_000, -100_000, -10))
        self.assertEqual((p["total_return_pct"], p["drawdown_pct"], p["index"]), (-1, -10, 99))
        recovery = calculate(self.book(DAY4), {}, [], {"INFY":12000}, [high, low])
        self.assertEqual(recovery["performance"]["drawdown_pct"], 0)
        self.assertEqual(recovery["performance"]["max_drawdown_pct"], -10)

    def test_stale_unknown_marks_and_manual_price_validation(self):
        report = dict(self.book(DAY2), source="kite")
        for raw in ({}, {"INFY":dict(price=10_000)}, self.state["quotes"],
                    {"INFY":dict(price=10_000, at=DAY3+"T00:00:00+05:30")},
                    {"INFY":dict(price=10_000, at=DAY2+"T10:12:00+05:30", fresh=False)}):
            result = calculate(report, raw, [])
            self.assertFalse(result["complete"])
            self.assertIsNone(result["nav"])
            self.assertIsNone(result["performance"])
            self.assertTrue(result["warnings"])
        quotes = {"INFY":dict(price=10_000, at=DAY1+"T20:00:00+00:00")}
        self.assertEqual(calculate(report, quotes, [])["positions"][0]["mark_source"], "quote")
        for marks in ({"INFY":True}, {"INFY":-1}, {"INFY":0}, {"INFY":100_000_001},
                      {"INFY":10.1}, {"TCS":100}, []):
            with self.assertRaises(ValueError):
                calculate(report, quotes, [], marks)
        self.assertEqual(calculate(report, {}, [], {"INFY":10001})["nav"], 1_000_100)

    def test_multi_symbol_attribution_is_exact_and_read_only(self):
        report = posttrade.example()
        original = deepcopy(report)
        marks = {"INFY":171_100, "RELIANCE":153_200}
        first = calculate(report, {}, [], marks)
        self.assertEqual(report, original)
        self.assertEqual(first, json.loads(json.dumps(first, allow_nan=False)))
        self.assertEqual(first["pnl"], 12_500)
        contributions = first["performance"]["attribution"]
        self.assertEqual([p["pnl"] for p in contributions], [500, 12_000])
        self.assertEqual(first["performance"]["return_pct"], 0.125)
        self.assertEqual(sum(p["pnl"] for p in contributions), first["pnl"])
        with self.assertRaises(ValueError):
            calculate(report, {}, [], marks, [first])
        with self.assertRaises(ValueError):
            calculate(dict(report, audit={"ok":False}), {}, [], marks)
        with self.assertRaises(ValueError):
            calculate(dict(report, summary=dict(report["summary"], payable=0)), {}, [], marks)

    def test_extreme_split_valuation_cannot_lose_precision_in_browser(self):
        self.post(DAY2, "settle")
        self.post(DAY2, "action", symbol="INFY", kind="SPLIT", numerator=10_000, denominator=1)
        self.post(DAY3, "action", symbol="INFY", kind="SPLIT", numerator=100, denominator=1)
        with self.assertRaisesRegex(ValueError, "integer range"):
            calculate(self.book(DAY3), {}, [], {"INFY":100_000_000})

    def test_zero_equity_does_not_invent_a_return(self):
        self.order(DAY1, "SELL", 100)
        self.post(DAY2, "settle")
        self.post(DAY2, "adjust", amount=-1_000_000, reason="Withdraw all")
        base = calculate(self.book(DAY2), {}, [])
        self.assertEqual(base["nav"], 0)
        self.post(DAY3, "adjust", amount=500_000, reason="Fresh capital")
        current = calculate(self.book(DAY3), {}, [], history=[base])
        self.assertIsNone(current["performance"]["return_pct"])
        self.assertIsNone(current["performance"]["index"])
        self.assertTrue(current["warnings"])


if __name__ == "__main__":
    unittest.main()
