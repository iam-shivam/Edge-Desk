"""Corporate action lifecycle and financial invariants across SQL engines."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.python.test_cases import CaseFixture, statement
from tests.python.test_nav_store import attach
from edgedesk.accounts.identity_store import Forbidden
from edgedesk.settlement import entitlements, posttrade
from edgedesk.settlement import daily_worker
from edgedesk.trading.paper_store import Conflict


def announcement(ref="DIV1", kind="DIVIDEND", terms="5.00,,", payment="2025-02-20"):
    return (",".join(entitlements.HEADER) + "\n" +
            f"{ref},INFY,{kind},2025-02-13,2025-02-17,2025-02-17,{payment},{terms}\n")


class ServicingStoreTests(CaseFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.service, self.nav = attach(self.store)
        self.book = self.store.book
        self.order("BUY", 100)
        self.now = (self.now + timedelta(days=3)).replace(hour=16, minute=5)
        self.settle()

    def order(self, side, qty):
        for cmd in (dict(action="tick", volume=200, price=10000),
                    dict(action="order", side=side, kind="MARKET", qty=qty)):
            result = self.book.submit(uuid4().hex, dict(cmd, symbol="INFY"))
            self.assertTrue(result["accepted"], result["receipt"])

    def settle(self):
        report = self.store.settlement.read(self.book)
        body = {k:report[k] for k in ("revision","version","as_of")}
        return self.store.settlement.submit(self.book, uuid4().hex, "settle", body)

    def register(self, csv=None, key=None):
        return self.service.command(self.admin, key or uuid4().hex, "import", None,
                                    dict(csv_text=csv or announcement()))["items"][0]

    def item(self):
        return self.service.listing(self.audit)["items"][0]

    def decide(self, row, op, user=None, **kwargs):
        return self.service.command(user or self.risk, uuid4().hex, op, row["id"], dict(
            version=row["version"], note="Checked issuer evidence.", **kwargs))["items"][0]

    def sale(self, qty):
        self.now += timedelta(days=1)
        self.order("SELL", qty)
        self.now += timedelta(days=1)
        self.settle()

    def test_record_date_survives_sale_concurrent_payment_and_credit_case(self):
        item = self.register()
        self.assertEqual((item["status"], item["held"], item["cash_delta"]), ("frozen", 100, 50000))
        with self.assertRaises(PermissionError):
            self.decide(item, "approve", self.admin)
        self.decide(item, "approve")
        self.sale(40)
        self.assertEqual(self.service.run_due(), 0)
        self.now += timedelta(days=1)
        before = self.book.read()
        accrued = self.nav.listing(self.admin)["report"]
        self.assertEqual(accrued["dividend_receivable"], 50000)
        gate = Barrier(2)

        def process(service):
            gate.wait(timeout=30)
            return service.run_due()

        with ThreadPoolExecutor(2) as pool:
            counts = list(pool.map(process, (self.service, attach(self.store)[0])))
        self.assertCountEqual(counts, [0, 1])
        self.assertEqual(self.service.run_due(), 0)
        report = self.store.settlement.read(self.book)
        self.assertEqual(report["summary"]["dividends"], 50000)
        self.assertEqual(report["positions"][0]["delivered_qty"], 60)
        self.assertEqual(report["events"][0]["eligible_qty"], 100)
        paid = self.nav.listing(self.admin)["report"]
        self.assertEqual(paid["dividend_receivable"], 0)
        self.assertEqual(paid["nav"], accrued["nav"])
        self.assertEqual(self.book.read(), before)
        benefit = self.item()
        self.assertEqual(benefit["status"], "paid")
        mismatch = dict(reported_cash=45000, reported_shares=0)
        for _ in range(2):
            benefit = self.decide(benefit, "reconcile", self.trader, **mismatch)
        view = self.store.listing(self.audit)
        case, = view["items"]
        self.assertEqual(case["id"], benefit["case_id"])
        self.assertEqual(case["differences"][0]["delta_paise"], -5000)
        case = self.change(case, "assign", self.trader, owner=self.trader["username"])
        with self.assertRaises(Conflict):
            self.change(case, "submit", self.trader, **statement(view, "DIV1"))
        corrected = self.decide(benefit, "reconcile", self.trader, reported_cash=50000, reported_shares=0)
        case = self.change(case, "submit", self.trader, **statement(view, "DIV1"))
        with self.assertRaises(PermissionError):
            self.decide(corrected, "reconcile", self.admin, **mismatch)
        self.change(case, "review", self.admin, decision="approve")
        self.assertEqual(self.item()["case_state"], "resolved")
        self.assertEqual(self.book.read(), before)

    def test_immutable_history_amendment_cancel_and_isolation(self):
        first = self.register(key="initial")
        self.assertEqual(self.register(key="initial"), first)
        self.assertEqual(self.register(), first)
        with self.assertRaises(Conflict):
            self.register(announcement("DUPLICATE"))
        with self.assertRaises(Conflict):
            self.register(announcement(terms="8,,"))
        updated = self.decide(first, "amend", self.admin, csv_text=announcement(terms="8,,"))
        self.assertEqual(updated["cash_delta"], 80000)
        self.assertEqual(updated["history"][0]["terms"]["amount"], 500)
        with self.assertRaises(Conflict):
            self.decide(first, "approve")
        approved = self.decide(updated, "approve")
        with self.assertRaises(PermissionError):
            self.decide(approved, "amend", self.admin, csv_text=announcement())
        returned = self.decide(approved, "return")
        self.assertIsNone(returned["checker"])
        self.assertEqual(self.decide(returned, "cancel")["status"], "cancelled")
        with self.assertRaises(Forbidden):
            self.service.command(self.audit, "denied", "import", None, dict(csv_text=announcement()))
        other, users = self.open("public")
        isolated = attach(other)[0]
        self.assertEqual(isolated.listing(users[0])["items"], [])
        with self.assertRaises(LookupError):
            isolated.command(users[0], "missing", "cancel", first["id"], dict(version=1, note="Should fail"))
        self.now += timedelta(days=7)
        self.assertEqual(self.service.run_due(), 0)

    def test_rollback_after_posting_then_restart(self):
        self.decide(self.register(), "approve")
        self.now += timedelta(days=3)
        before = self.store.settlement.read(self.book)
        with patch.object(self.service, "_record", side_effect=RuntimeError("Lost process")):
            with self.assertRaises(RuntimeError):
                self.service.run_due()
        self.assertEqual(self.item()["status"], "approved")
        self.assertEqual(self.store.settlement.read(self.book)["events"], before["events"])
        self.assertEqual(attach(self.store)[0].run_due(), 1)
        self.assertEqual(self.item()["settlement_version"], before["version"] + 1)

    def test_disabled_reviewer_forces_review_without_payment(self):
        self.decide(self.register(), "approve")
        identity = self.store.identity
        with identity._write() as db:
            db.execute(identity.users.update().where(identity.users.c.account == "demo",
                identity.users.c.id == self.risk["id"]).values(enabled=False))
        self.now += timedelta(days=3)
        self.assertEqual(self.service.run_due(), 1)
        self.assertEqual(self.item()["status"], "review")
        self.assertEqual(self.store.settlement.read(self.book)["summary"]["dividends"], 0)

    def test_share_award_after_full_exit_and_manual_duplicate_guard(self):
        bonus = self.register(announcement("B1", "BONUS", ",1,2"))
        self.assertEqual(bonus["share_delta"], 50)
        self.decide(bonus, "approve")
        report = self.store.settlement.read(self.book)
        with self.assertRaises(ValueError):
            self.store.settlement.submit(self.book, "manual", "action", dict(
                symbol="INFY", kind="BONUS", numerator=1, denominator=2,
                version=report["version"], revision=report["revision"], as_of=report["today"]))
        self.sale(100)
        self.now += timedelta(days=1)
        self.assertEqual(self.service.run_due(), 1)
        report = self.store.settlement.read(self.book)
        self.assertEqual(report["positions"][0]["delivered_qty"], 50)
        self.assertTrue(report["audit"]["ok"])
        self.assertTrue(posttrade.change(report, "statement", dict(csv_text=report["statement_template"]))[1]["ok"])
        self.assertFalse(self.nav.listing(self.audit)["report"]["complete"])
        self.assertEqual(self.item()["status"], "paid")

    def test_cutoff_and_calendar_recovery(self):
        self.now = self.now.replace(hour=15)
        self.assertEqual(self.register()["status"], "scheduled")
        self.assertEqual(self.service.run_due(), 0)
        self.now = self.now.replace(hour=16)
        self.assertEqual(self.service.run_due(), 1)
        self.decide(self.item(), "approve")
        r = self.store.settlement.read(self.book)
        self.store.settlement.submit(self.book, "calendar", "calendar",
            dict(holidays=["2025-02-20"], revision=r["revision"], version=r["version"], as_of=r["today"]))
        self.now += timedelta(days=3)
        self.assertEqual(self.service.run_due(), 0)
        self.now += timedelta(days=1)
        self.assertEqual(self.service.run_due(), 1)
        self.assertEqual(self.item()["status"], "paid")

    def test_headless_payment_requires_explicit_worker_option(self):
        self.decide(self.register(), "approve")
        self.now += timedelta(days=3)
        daily_worker.run(self.book, "default")
        self.assertEqual(self.item()["status"], "approved")
        for _ in range(2):
            self.assertFalse(daily_worker.run(self.book, "default", include_entitlements=True)["needs_attention"])
        self.assertEqual(self.item()["status"], "paid")
        self.assertEqual(self.store.settlement.read(self.book)["summary"]["dividends"], 50000)
