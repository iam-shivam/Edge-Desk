"""Offline checks for registration, historical holdings and exact benefits."""
from copy import deepcopy
import unittest

from edgedesk.settlement import entitlements as engine
from edgedesk.settlement import posttrade


DIVIDEND = dict(reference="ABC-01", symbol="RELIANCE", kind="DIVIDEND",
                announcement_date="2025-02-10", ex_date="2025-02-14",
                record_date="2025-02-14", payment_date="2025-02-21", amount=500)
HEADER = ",".join(engine.HEADER) + "\n"
ROW = "abc-01,reliance,dividend,2025-02-10,2025-02-14,2025-02-14,2025-02-21,5.00,,\n"


def shares(kind, num, den):
    return dict(DIVIDEND, kind=kind, amount=None, numerator=num, denominator=den)


def settled_book():
    """100 bought before record, 40 sold later at cost. Both obligations delivered."""
    first = dict(id="1-1", order_id=1, revision=1, trade_date="2025-02-13", symbol="RELIANCE",
                 side="BUY", qty=100, price=10_000, amount=1_000_000, realized=0)
    later = dict(first, id="2-2", order_id=2, revision=2, trade_date="2025-02-17",
                 side="SELL", qty=40, amount=400_000)
    summary = dict(day="2025-02-17", cash=9_400_000, realized=0, unrealized=0, equity=10_000_000)
    view = dict(summary=summary, positions=[dict(symbol="RELIANCE", qty=60, cost=600_000, unrealized=0)])
    paper = dict(initial=10_000_000, fills=[first, later], view=view, revision=2,
                 audit=dict(errors=[], ok=True))
    events = [dict(kind="SETTLE", version=rev, revision=rev, as_of=day,
                   batch=[dict(id=item["id"], due_date=day)])
              for rev, item, day in ((1, first, "2025-02-14"), (2, later, "2025-02-18"))]
    report = posttrade.report(paper, "demo", "2025-02-21", events)
    assert report["audit"]["ok"]
    return report


class AnnouncementTests(unittest.TestCase):
    def test_csv_and_manual_terms_have_same_canonical_identity(self):
        material = "\ufeff" + HEADER + ROW + ROW.replace("abc-01", "abc-02").replace("5.00", "0.01")
        first, second = engine.parse(material.replace("\n", "\r\n"))
        self.assertEqual(first, engine.validate(DIVIDEND))
        self.assertEqual(first, engine.validate(first))
        self.assertIsNone(first["denominator"])
        self.assertEqual(second["amount"], 1)
        split = ROW.replace("5.00,,", ",3,2").replace("dividend", "SPLIT")
        self.assertEqual(engine.parse(HEADER+split), [engine.validate(shares("SPLIT", 3, 2))])

    def test_missing_dates_unknown_terms_invalid_values(self):
        for changes in (dict(reference=" A B "), dict(reference="x"*49), dict(reference="=A1"),
                        dict(reference="İ"), dict(symbol="UNKNOWN"), dict(kind="RIGHTS"),
                        dict(announcement_date="2025-02-15"), dict(ex_date="2025-02-16"),
                        dict(record_date="2025-02-29"), dict(payment_date="2025-02-13"),
                        dict(record_date="20250214"), dict(payment_date="9999-12-31"),
                        dict(amount=0), dict(amount=100_000_001), dict(amount=100.0), dict(amount=True),
                        dict(amount="500"), dict(denominator=1), dict(version=2)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                engine.validate(dict(DIVIDEND, **changes))
        for term in engine.DATES:
            with self.subTest(term=term), self.assertRaises(ValueError):
                engine.validate({k:v for k,v in DIVIDEND.items() if k != term})

    def test_only_positive_whole_ratios_and_forward_splits(self):
        for action in (shares("SPLIT", 1, 2), shares("SPLIT", 2, 2), shares("BONUS", 0, 1),
                       shares("BONUS", 1, None), shares("BONUS", 1, True), shares("SPLIT", 10_001, 1),
                       dict(shares("BONUS", 1, 2), amount=40)):
            with self.subTest(action=action), self.assertRaises(ValueError):
                engine.validate(action)

    def test_csv_is_bounded_and_rejects_partial_or_conflicting_records(self):
        rows = "".join(ROW.replace("abc-01", str(i)) for i in range(engine.MAX_ROWS))
        self.assertEqual(len(engine.parse(HEADER + rows)), engine.MAX_ROWS)
        for text in ("", HEADER, ROW, HEADER+ROW+ROW.upper(), HEADER+rows+ROW,
                     HEADER+ROW.replace("abc-01", '"abc\n01"'), HEADER+ROW.replace("5.00", "1e3"),
                     HEADER+ROW.replace("5.00", "1.234"), HEADER+ROW.replace("5.00", "NaN"),
                     HEADER+ROW.replace("5.00", "-5"), HEADER+ROW.replace("5.00,,", ",2.5,1"),
                     HEADER+ROW+ROW.rstrip(",\n"), HEADER+ROW+'"broken',
                     HEADER+"x"*engine.MAX_BYTES, HEADER+"\ud800"):
            with self.subTest(length=len(text)), self.assertRaises(ValueError):
                engine.parse(text)


class EntitlementTests(unittest.TestCase):
    def test_payment_uses_evidence_at_record_even_after_later_sale(self):
        report = settled_book()
        original = deepcopy(report)
        self.assertEqual(report["positions"][0]["delivered_qty"], 60)
        result = engine.evaluate(report, DIVIDEND)
        self.assertEqual(result["status"], "eligible")
        self.assertEqual((result["held"], result["cash_delta"], result["share_delta"]), (100, 50_000, 0))
        self.assertEqual(engine.evaluate(report, DIVIDEND, frozen=result), result)
        self.assertEqual(report, original)
        self.assertEqual(engine.evaluate(report, dict(DIVIDEND, record_date="2025-02-18"))["held"], 60)

    def test_pending_delivery_only_blocks_when_due_by_record(self):
        report = posttrade.example()
        self.assertEqual(engine.evaluate(report, DIVIDEND)["held"], 10)
        result = engine.evaluate(report, dict(DIVIDEND, record_date="2025-02-17"))
        self.assertEqual((result["status"], result["cash_delta"]), ("review", 0))
        self.assertEqual(engine.evaluate(report, dict(DIVIDEND, symbol="INFY"))["status"], "ineligible")
        report = settled_book()
        report["fills"][-1]["settled_on"] = "2025-02-17"
        self.assertEqual(engine.evaluate(report, DIVIDEND)["status"], "review")

    def test_prior_share_credits_count_once_and_future_changes_do_not_leak(self):
        report = settled_book()
        for reference, day, qty in (("EARLIER", "2025-02-14", 40),
                                    ("LATER", "2025-02-18", 20), ("ABC-01", "2025-02-14", 70)):
            report["events"].insert(0, dict(kind="BONUS", symbol="RELIANCE", reference=reference,
                                            as_of=day, share_delta=qty))
        result = engine.evaluate(report, shares("BONUS", 1, 2))
        self.assertEqual((result["held"], result["share_delta"]), (140, 70))
        report["events"].insert(0, dict(kind="SPLIT", symbol="RELIANCE", as_of="2025-02-14", share_delta=100))
        self.assertEqual(engine.evaluate(report, shares("BONUS", 1, 2), frozen=result)["status"], "review")

    def test_share_ratio_meaning_and_fractional_review(self):
        report = settled_book()
        for kind, qty in (("SPLIT", 50), ("BONUS", 150)):
            result = engine.evaluate(report, shares(kind, 3, 2))
            self.assertEqual((result["status"], result["share_delta"], result["cash_delta"]),
                             ("eligible", qty, 0))
        for kind, num in (("SPLIT", 4), ("BONUS", 1)):
            result = engine.evaluate(report, shares(kind, num, 3))
            self.assertEqual((result["status"], result["share_delta"]), ("review", 0))
            self.assertEqual((result["fraction_numerator"], result["fraction_denominator"]), (1, 3))

    def test_projection_and_audit_fail_closed(self):
        report = settled_book()
        for overrides, expected in ((dict(today="2025-02-12", as_of="2025-02-12"), "scheduled"),
                                    (dict(as_of="2025-02-25"), "review"),
                                    (dict(as_of="2025-02-13"), "review"),
                                    (dict(audit={"ok":False}), "review")):
            result = engine.evaluate(dict(report, **overrides), DIVIDEND)
            self.assertEqual((result["status"], result["cash_delta"]), (expected, 0))

    def test_changed_frozen_value_or_excessive_benefit_needs_review(self):
        report = settled_book()
        prior = engine.evaluate(report, DIVIDEND)
        changed = engine.evaluate(report, dict(DIVIDEND, amount=501), frozen=prior)
        self.assertEqual((changed["status"], changed["cash_delta"]), ("review", 0))
        report["events"].append(dict(kind="BONUS", symbol="RELIANCE", as_of="2025-02-14",
                                     share_delta=1_000_000))
        for action in (dict(DIVIDEND, amount=100_000_000), shares("SPLIT", 1_000, 1)):
            result = engine.evaluate(report, action)
            self.assertEqual((result["status"], result["cash_delta"], result["share_delta"]), ("review", 0, 0))
