"""Pure FIX clearing, netting, late correction and DvP checks. No external services."""
import unittest

from edgedesk.settlement.clearing import Clearing, Inconsistent, OPENING, add, decode
from edgedesk.trading import fix_wire


def event(seq, qty, price, side="1", kind="F", ref=None, symbol="INFY", day="2026-12-18"):
    return dict(action="execution", cursor=seq, execution=f"E{seq:06}", order="O" + side + symbol,
                side=side, symbol=symbol, event=kind, ref=ref, qty=qty, price=price, day=day)


def deliver(number=1, day="2026-12-21", percent=100):
    return dict(action="deliver", batch=number, day=day, percent=percent)


class ClearingTests(unittest.TestCase):
    def setUp(self):
        self.book = Clearing()

    def test_multilateral_netting_and_delivery(self):
        book = self.book
        book.execution(event(1, 100, 10000))
        book.execution(event(2, 40, 10100, side="2"))
        only, = book.pending()
        self.assertEqual(only["due"], "2026-12-21")
        self.assertEqual(only["gross"], 1404000)
        self.assertEqual(only["total"], {"INFY":60, "INR":-596000})
        self.assertEqual(len(only["members"]), 3)
        self.assertFalse(add(*only["members"].values()))
        book.lock(only["due"])
        part = book.apply(deliver(percent=25))
        self.assertEqual(part["desk"], {"INFY":15, "INR":-149000})
        self.assertFalse(add(part["desk"], part["house"]))
        self.assertEqual(book.apply(deliver())["status"], "SETTLED")
        report = book.report("2026-12-21")
        self.assertEqual(report["balances"], {"INFY":60, "INR":OPENING-596000})
        self.assertFalse(report["outstanding"])
        self.assertEqual(part["remaining"], {"INFY":45, "INR":-447000})
        with self.assertRaises(ValueError):
            book.apply(deliver())

    def test_signed_adjustments_and_late_reversal_preserve_locked_batch(self):
        book = self.book
        book.execution(event(1, 40, 10000))
        book.execution(event(2, 10, 10000))
        delta = book.execution(event(3, 10, 9995, kind="G", ref="E000002"))
        self.assertEqual(delta["delta"], {"INR":50})
        book.lock("2026-12-21")
        first = book.apply(deliver())
        self.assertEqual(first["desk"], {"INFY":50, "INR":-499950})
        undo = book.execution(event(4, 10, 9995, kind="H", ref="E000003"))
        self.assertEqual(undo["delta"], {"INFY":-10, "INR":99950})
        self.assertEqual(undo["due"], "2026-12-22")
        book.lock("2026-12-22")
        book.apply(deliver(2, "2026-12-22"))
        self.assertEqual(book.report("2026-12-22")["settled"], {"INFY":40, "INR":-400000})
        self.assertEqual(book.batches[0]["total"], first["desk"])
        self.assertEqual(len(book.ledger), 2)

    def test_holiday_failure_retry_and_exact_residuals(self):
        book = self.book
        book.execution(event(1, 7, 9995))
        book.calendar(["2026-12-21"])
        self.assertEqual(book.pending()[0]["due"], "2026-12-22")
        with self.assertRaises(ValueError):
            book.lock("2026-12-21")
        book.lock("2026-12-22")
        with self.assertRaises(ValueError):
            book.calendar([])
        for day in ("2026-12-21", "2026-12-26"):
            with self.assertRaises(ValueError):
                book.apply(deliver(day=day))
        failure = book.apply(dict(action="fail", batch=1, day="2026-12-22", reason="Settlement outage"))
        self.assertEqual(failure["status"], "FAILED")
        self.assertFalse(book.delivered)
        with self.assertRaises(ValueError):
            book.apply(deliver(day="2026-12-22", percent=1))
        self.assertEqual(book.apply(deliver(day="2026-12-22", percent=50))["desk"], {"INR":-29985, "INFY":3})
        self.assertEqual(book.apply(deliver(day="2026-12-23"))["desk"], {"INR":-39980, "INFY":4})
        self.assertTrue(book.report("2026-12-23")["audit"]["ok"])

    def test_zero_net_and_cash_only_cycles(self):
        book = self.book
        book.execution(event(1, 10, 9000))
        book.execution(event(2, 10, 9000, side="2"))
        self.assertEqual(book.lock("2026-12-21")["status"], "NETTED")
        self.assertIsNone(book.current)
        book.execution(event(3, 10, 9100, side="2", kind="G", ref="E000002"))
        self.assertEqual(book.pending()[0]["total"], {"INR":1000})
        book.lock("2026-12-22")
        book.apply(deliver(2, "2026-12-22"))
        self.assertEqual(book.report("2026-12-22")["balances"], {"INR":OPENING+1000})

    def test_corrupt_or_duplicate_execution_and_stale_ref(self):
        book = self.book
        book.execution(event(1, 10, 10000))
        book.execution(event(2, 8, 9995, kind="G", ref="E000001"))
        for invalid in (event(4, 1, 9900), dict(event(3, 8, 9995), execution="E000001"),
                        event(3, 1, 9900, kind="H", ref="E000001"),
                        event(3, 1, 9900, kind="H", ref="E000002"),
                        event(3, 1, 9900, symbol="TCS", kind="G", ref="E000002")):
            with self.assertRaises(Inconsistent):
                book.execution(invalid)
        self.assertEqual(book.report("2026-12-22")["active"], 1)

    def test_symbol_and_date_separation_and_no_clock_rollback(self):
        book = self.book
        book.execution(event(1, 2, 10000))
        book.execution(event(2, 3, 20000, symbol="TCS"))
        book.execution(event(3, 1, 9000, side="2", day="2026-12-21"))
        self.assertEqual(len(book.pending()), 2)
        self.assertEqual(book.pending()[0]["total"], {"INR":-80000, "TCS":3, "INFY":2})
        book.lock("2026-12-21")
        with self.assertRaises(ValueError):
            book.lock("2026-12-22")
        book.apply(deliver(day="2026-12-24"))
        book.lock("2026-12-22")
        with self.assertRaises(ValueError):
            book.apply(deliver(2, "2026-12-23"))
        book.apply(deliver(2, "2026-12-24"))
        self.assertEqual(book.report("2026-12-24")["settled"]["INFY"], 1)

    def test_partial_basket_preserves_ratios_and_cash_residual(self):
        book = self.book
        book.execution(event(1, 3, 10000))
        book.execution(event(2, 1, 9995, side="2"))
        book.execution(event(3, 4, 20000, symbol="TCS"))
        book.lock("2026-12-21")
        with self.assertRaises(ValueError):
            book.apply(deliver(percent=49))
        self.assertEqual(book.apply(deliver(percent=50))["desk"],
                         {"INFY":1, "TCS":2, "INR":-50002})
        self.assertEqual(book.apply(deliver())["desk"], {"INFY":1, "TCS":2, "INR":-50003})
        self.assertFalse(book.report("2026-12-21")["outstanding"])

    def test_shortfall_moves_neither_leg(self):
        for side, qty, reason in (("2", 1, "Securities unavailable"), ("1", 1001, "Cash unavailable")):
            book = Clearing()
            book.execution(event(1, qty, 10000, side=side))
            book.lock("2026-12-21")
            failed = book.apply(deliver())
            self.assertEqual(failed["reason"], reason)
            self.assertFalse(failed["desk"] or failed["house"] or book.delivered)
            self.assertTrue(book.report("2026-12-21")["outstanding"])

    def test_wire_time_converts_to_ist_and_venue_must_agree(self):
        trade = dict(order="O1", symbol="INFY", side="1", qty=10, price=10000, cumulative=10)
        frame = fix_wire.encode("8", 1, {17:"E000001", 37:"O1", 55:"INFY", 54:"1", 32:10,
                                        31:"100", 14:10, 150:"F"}, sender="VENUE", target="DROP",
                                sent_at="20261221-18:31:01.100").decode()
        self.assertEqual(decode(frame, 1, {"E000001":trade})["day"], "2026-12-22")
        with self.assertRaises(Inconsistent):
            decode(frame, 2, {"E000001":trade})
        with self.assertRaises(Inconsistent):
            decode(frame, 1, {"E000001":dict(trade, price=9995)})
