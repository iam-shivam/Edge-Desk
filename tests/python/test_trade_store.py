"""Exercise the financial boundary under concurrent operators and worker recovery."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.python.test_cases import CaseFixture, statement
from edgedesk.settlement.trade_store import TradeStore, TradeWorker
from edgedesk.trading.paper_store import Conflict


class TradeStoreTests(CaseFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.trades = self.attach(self.store)
        for cmd in [dict(action="tick", price=10000, volume=2),
                    dict(action="order", side="BUY", kind="MARKET", qty=4),
                    dict(action="tick", price=10200, volume=2)]:
            result = self.store.book.submit(uuid4().hex, dict(cmd, symbol="INFY"))
            self.assertTrue(result["accepted"])
        self.before = self.store.book.read()
        self.view = self.trades.listing(self.trader)
        self.csv = self.view["csv_template"]
        self.assertEqual(len(self.csv.splitlines()), 3)
        self.offset = self.csv.replace(",100.00,", ",101.00,").replace(",102.00,", ",101.00,")
        self.body = {k:self.view[k] for k in ("revision", "version", "trade_date", "settings_version", "settings")}

    @staticmethod
    def attach(cases):
        store = TradeStore(cases.book, cases.settlement, cases)
        store.start()
        return store

    def submit(self, csv, key=None):
        return self.trades.command(self.trader, key or uuid4().hex, "import", dict(self.body, csv_text=csv))

    def bulk(self, suffix=""):
        return self.csv + "".join(
            f"{self.view['trade_date']},X{i}{suffix},5,INFY,BUY,1,1.00,0.00\n" for i in range(101))

    def test_offsetting_errors_caught_and_reviewed_under_original_schedule(self):
        preview = self.trades.preview(self.trader, dict(self.body, csv_text=self.offset))
        self.assertEqual(preview["summary"]["exceptions"], 2)
        self.assertFalse(self.store.listing(self.audit)["items"])
        result = self.submit(self.offset)
        view = self.store.listing(self.admin)
        case, = view["items"]
        self.assertEqual(case["id"], result["case_id"])
        self.assertEqual(case["trade_batch_id"], result["id"])
        self.assertEqual(sum(d["delta_paise"] for d in case["differences"]), 0)
        self.assertEqual([d["issues"] for d in case["differences"]], [["price"], ["price"]])
        self.trades.command(self.admin, "rates", "settings", dict(
            settings_version=0, settings=self.view["presets"]["intraday"]))
        self.assertEqual(self.trades.detail(self.audit, result["id"])["settings"], self.body["settings"])
        case = self.change(case, "assign", self.trader, owner=self.trader["username"])
        for csv in (self.offset, "\n".join(line.rsplit(",", 1)[0] + "," if i else line
                                          for i, line in enumerate(self.csv.splitlines()))):
            with self.assertRaises(Conflict):
                self.change(case, "submit", self.trader, **statement(view, csv))
        with self.assertRaises(ValueError):
            self.change(case, "submit", self.trader, **statement(view, view["statement_template"]))
        case = self.change(case, "submit", self.trader, **statement(view, self.csv))
        with self.assertRaises(PermissionError):
            self.change(case, "review", self.trader, decision="approve")
        case = self.change(case, "review", self.risk, decision="approve")
        self.assertEqual(case["state"], "resolved")
        self.assertEqual(len(case["history"]), 4)
        self.assertEqual(self.store.book.read(), self.before)
        self.assertEqual(self.store.settlement.read(self.store.book)["events"], [])

    def test_symbol_break_is_high_even_with_equal_price_and_quantity(self):
        self.submit(self.csv.replace(",INFY,", ",TCS,", 1))
        case, = self.store.listing(self.audit)["items"]
        self.assertEqual(case["severity"], "high")
        self.assertEqual(case["differences"][0]["symbol"], "INFY → TCS")

    def test_fee_correction_requires_matching_new_batch_and_review(self):
        settings = self.view["presets"]["intraday"]
        rates = dict(settings=settings, settings_version=0)
        self.trades.command(self.admin, "setrates", "settings", rates)
        self.body.update(settings=settings, settings_version=1)
        original = self.submit(self.csv)
        self.assertEqual(original["lines"][0]["issues"], ["charges"])
        updated = self.trades.command(self.risk, "fixrates", "settings", dict(
            settings=self.view["settings"], settings_version=1))
        self.body.update(settings=updated["settings"], settings_version=2)
        valid = self.submit(self.csv)
        self.assertEqual(valid["summary"]["exceptions"], 0)
        view = self.store.listing(self.trader)
        case = self.change(view["items"][0], "assign", self.trader, owner=self.trader["username"])
        for ref, csv in ((original["id"], self.csv), (None, self.csv), (valid["id"], self.offset)):
            with self.assertRaises(Conflict):
                self.change(case, "submit", self.trader, replacement_batch_id=ref, **statement(view, csv))
        pending = self.change(case, "submit", self.trader, replacement_batch_id=valid["id"],
                              **statement(view, self.csv))
        self.assertEqual(pending["history"][-1]["replacement_batch_id"], valid["id"])
        self.assertEqual(pending["history"][-1]["settings_version"], 2)
        self.assertEqual(self.change(pending, "review", self.admin, decision="approve")["state"], "resolved")
        self.assertEqual(self.trades.detail(self.audit, original["id"])["settings"], settings)
        self.assertEqual(self.store.book.read(), self.before)

    def test_concurrent_equivalent_imports_share_one_receipt_chain(self):
        head, first, second = self.offset.splitlines()
        reordered = "\r\n".join((head, second, first)).replace("INFY", "infy")
        gate = Barrier(2)

        def submit(csv):
            gate.wait(timeout=30)
            return self.submit(csv)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(submit, (reordered, self.offset)))
        self.assertEqual({r["replayed"] for r in results}, {False, True})
        self.assertEqual(len({r["id"] for r in results}), 1)
        item, = self.store.listing(self.audit)["items"]
        self.assertEqual(len(item["history"]), 1)
        self.assertEqual(len(self.trades.listing(self.admin)["history"]), 1)
        self.assertEqual(self.store.book.read(), self.before)

    def test_account_scope_and_permanent_request_receipt(self):
        result = self.submit(self.offset, "original")
        self.assertTrue(self.submit(self.offset, "original")["replayed"])
        with self.assertRaises(Conflict):
            self.submit(self.csv, "original")
        other, users = self.open("public")
        sibling = self.attach(other)
        self.assertEqual(sibling.listing(users[0])["history"], [])
        self.assertFalse(other.listing(users[0])["items"])
        with self.assertRaises(LookupError):
            sibling.detail(users[0], result["id"])
        self.assertEqual(self.trades.listing(self.admin, "2025-02-13")["charges"]["lines"], [])
        with self.assertRaises(ValueError):
            self.trades.listing(self.admin, "2025-02-15")

    def test_transaction_rollback_and_queue_recovery(self):
        original = self.store.open_trade

        def crash(*args):
            original(*args)
            raise RuntimeError("Simulated loss after case creation")

        with patch.object(self.store, "open_trade", crash):
            with self.assertRaises(RuntimeError):
                self.submit(self.offset, "retry")
            self.assertEqual(self.trades.listing(self.trader)["history"], [])
            job = self.submit(self.bulk(), "retry")
            self.assertEqual(job["status"], "queued")
            with self.assertRaises(RuntimeError):
                self.trades.process_one()
        self.assertFalse(self.store.listing(self.audit)["items"])
        self.assertEqual(self.trades.detail(self.admin, job["id"])["status"], "queued")
        recovered = self.attach(self.store)
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda s:s.process_one(), [self.trades, recovered]))
        self.assertCountEqual(outcomes, [True, False])
        done = self.submit(self.bulk(), "retry")
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["summary"]["exceptions"], 101)
        self.assertEqual(len(self.store.listing(self.audit)["items"]), 1)
        self.assertEqual(self.store.book.read(), self.before)

    def test_worker_resumes_after_restart_and_releases_connection(self):
        job = self.submit(self.bulk())
        recovered = self.attach(self.store)
        self.assertTrue(recovered.resume)
        worker = TradeWorker(recovered)
        done = Event()
        process = recovered.process_one

        def process_and_signal():
            worked = process()
            if worked:
                done.set()
            return worked

        with patch.object(recovered, "process_one", process_and_signal):
            worker.start()
            try:
                self.assertTrue(done.wait(15))
            finally:
                worker.stop()
        self.assertFalse(worker.thread.is_alive())
        self.assertFalse(self.attach(self.store).resume)
        self.assertEqual(recovered.detail(self.admin, job["id"])["status"], "completed")

    def test_revocation_and_new_fills_fence_pending_imports(self):
        first = self.submit(self.bulk())
        self.store.book.submit("more", dict(action="tick", symbol="INFY", price=10300, volume=100))
        self.store.book.submit("buy", dict(action="order", symbol="INFY", side="BUY", kind="MARKET", qty=1))
        self.assertTrue(self.trades.process_one())
        self.assertEqual(self.trades.detail(self.admin, first["id"])["status"], "failed")
        self.body["revision"] = self.store.book.read()["revision"]
        second = self.submit(self.bulk())
        identity = self.store.identity
        with identity._write() as db:
            db.execute(identity.users.update().where(identity.users.c.account == "demo",
                identity.users.c.id == self.trader["id"]).values(enabled=False))
        self.assertTrue(self.trades.process_one())
        self.assertEqual(self.trades.detail(self.admin, second["id"])["status"], "failed")
        self.assertEqual(self.store.listing(self.audit)["items"], [])
