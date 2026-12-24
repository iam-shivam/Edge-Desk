"""Disposable SQLite / PostgreSQL checks for simulated settlement and audit."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.schema import CreateSchema, DropSchema
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for delivery and audit API tests") from exc

from edgedesk.web.paper_api import create_app
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction
from edgedesk.settlement.posttrade_api import BASE
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.market.research import IST


FRIDAY = "2025-02-14"
MONDAY = "2025-02-17"
TUESDAY = "2025-02-18"
ORIGIN = "http://127.0.0.1:8787"


def clock():
    return datetime(2025, 2, 14, 10, 20, tzinfo=IST)


def request(result, **values):
    return {k:result[k] for k in ("revision","version","as_of")} | values


def tick(price, volume):
    return dict(action="tick", symbol="INFY", price=price, volume=volume)


def order(side, qty):
    return dict(action="order", symbol="INFY", side=side, qty=qty, kind="MARKET")


class PostTradeStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_posttrade_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options": "-csearch_path=" + schema})
        else:
            self.engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "paper.db")
        self.addCleanup(self.engine.dispose)
        self.book = PaperStore(self.engine, "demo", clock)
        self.book.start()
        self.store = self.open_store()
        self.trade(tick(10000, 3), order("BUY", 5), tick(10050, 20))

    def open_store(self, source="demo"):
        store = PostTradeStore(self.engine, source)
        store.start()
        return store

    def trade(self, *commands):
        for cmd in commands:
            reply = self.book.submit(uuid4().hex, cmd)
            self.assertTrue(reply["accepted"], reply["receipt"])

    def submit(self, key, op, **values):
        return self.store.submit(self.book, key, op, request(self.store.read(self.book), **values))

    def test_partial_and_multi_order_fills_calendar_loss_and_restart(self):
        self.trade(order("SELL", 2), tick(9900, 2), order("SELL", 3), tick(9800, 20))
        self.trade(tick(10000, 1), order("BUY", 3), order("BUY", 2), tick(10000, 10))
        declined = self.book.submit("declined", order("SELL", 100))
        self.assertFalse(declined["accepted"])
        original = self.book.read()
        report = self.store.read(self.book)
        self.assertEqual(len(report["fills"]), 8)
        self.assertEqual([f["qty"] for f in reversed(report["fills"])], [3, 2, 2, 2, 1, 1, 2, 2])
        self.assertEqual(len(set(f["id"] for f in report["fills"])), 8)
        self.assertTrue(report["audit"]["ok"])
        self.assertEqual(report["summary"]["realized"], -400)
        self.assertEqual(report["summary"]["pending"], 8)
        report = self.submit("calendar", "calendar", holidays=[MONDAY])
        self.assertTrue(all(f["due_date"] == TUESDAY for f in report["fills"]))
        with self.assertRaises(ValueError):
            self.submit("monday", "settle", as_of=MONDAY)
        result = self.submit("close", "settle", as_of=TUESDAY)
        s = result["summary"]
        self.assertEqual((s["settled"], s["settled_realized"], s["due"]), (8, -400, 0))
        self.assertEqual((s["cash"], s["settled_cash"]), (9949600, 9949600))
        self.assertEqual(self.open_store().read(self.book)["events"], result["events"])
        self.assertEqual(self.book.read(), original)
        self.assertTrue(self.book.reconcile()["ok"])
        with self.assertRaises(ValueError):
            self.submit("empty", "settle")

    def test_corporate_events_are_hypothetical_and_preserve_total_basis(self):
        before = self.book.read()
        self.submit("close", "settle", as_of=MONDAY)
        with self.assertRaises(ValueError):
            self.submit("fraction", "action", symbol="INFY", kind="BONUS", numerator=1, denominator=2)
        self.submit("split", "action", symbol="INFY", kind="SPLIT", numerator=2, denominator=1)
        self.submit("bonus", "action", symbol="INFY", kind="BONUS", numerator=1, denominator=2)
        result = self.submit("div", "action", symbol="INFY", kind="DIVIDEND", amount=25)
        with self.assertRaises(ValueError):
            self.submit("divdup", "action", symbol="INFY", kind="DIVIDEND", amount=25)
        position, = result["positions"]
        self.assertEqual((position["delivered_qty"], position["qty"], position["settled_cost"]), (15, 5, 50100))
        self.assertEqual(result["summary"]["dividends"], 375)
        self.assertEqual(self.book.read(), before)
        self.trade(order("SELL", 5))
        updated = self.submit("second", "settle", as_of=TUESDAY)
        p, = updated["positions"]
        self.assertEqual((p["delivered_qty"], p["settled_cost"], p["qty"]), (10, 33400, 0))
        self.assertEqual(updated["summary"]["settled_realized"], 33550)
        self.assertTrue(updated["audit"]["ok"])
        statement = self.submit("compare", "statement", csv_text=updated["statement_template"])
        self.assertTrue(statement["statement"]["ok"])

    def test_adjustment_checks_commitments_and_reverses_without_erasing_history(self):
        original = self.book.read()
        initial = self.store.read(self.book)
        self.assertEqual(initial["statement_status"], "UNCHECKED")
        with self.assertRaises(ValueError):
            self.submit("overdraw", "adjust", reason="Cash withdrawn", amount=-9_950_000)
        check = self.submit("first", "statement", csv_text=initial["statement_template"])
        self.assertEqual(check["statement_status"], "MATCHED")
        entry = self.submit("fee", "adjust", reason="Simulated fee adjustment", amount=-350)
        self.assertEqual(entry["statement_status"], "STALE")
        adjusted = self.submit("close", "settle", as_of=MONDAY)
        self.assertEqual(adjusted["summary"]["settled_cash"], original["account"]["summary"]["cash"]-350)
        self.assertEqual(adjusted["summary"]["realized"], 0)
        reversal = self.submit("reverse", "adjust", reason="Reverse fee in event 2", amount=350)
        self.assertEqual(reversal["summary"]["adjustments"], 0)
        self.assertEqual(reversal["summary"]["settled_cash"], original["account"]["summary"]["cash"])
        self.assertEqual(self.book.read(), original)
        records = self.open_store().read(self.book)["events"]
        self.assertEqual(records[2], entry["receipt"])
        self.assertEqual(records[0]["cash_delta"], 350)
        self.assertEqual(records[2]["cash_delta"], -350)

    def test_concurrent_retry_is_idempotent_and_stale_revision_is_rejected(self):
        payload = request(self.store.read(self.book), as_of=MONDAY)
        stores = [self.open_store() for _ in range(4)]
        ready = Barrier(4)

        def submit(store):
            ready.wait(timeout=30)
            return store.submit(self.book, "batch-1", "settle", payload)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(submit, stores))
        self.assertEqual(sum(not r["replayed"] for r in results), 1)
        self.assertEqual(self.store.read(self.book)["version"], 1)
        self.assertTrue(all(r["receipt"] == results[0]["receipt"] for r in results))
        with self.assertRaises(Conflict):
            self.store.submit(self.book, "batch-1", "audit", payload)
        with self.assertRaises(Conflict):
            self.store.submit(self.book, "stale", "settle", payload)
        new = request(self.store.read(self.book))
        self.trade(order("BUY", 1))
        with self.assertRaises(Conflict):
            self.store.submit(self.book, "late", "audit", new)

    def test_tamper_detection_and_source_isolation(self):
        self.submit("record", "audit")
        remote = PaperStore(self.engine, "public", clock)
        remote.start()
        other = self.open_store("public")
        self.assertEqual(other.read(remote)["version"], 0)
        with self.assertRaises(ValueError):
            self.store.read(remote)
        self.assertTrue(other.submit(remote, "record", "audit", request(other.read(remote)))["audit"]["ok"])
        log = self.store.log
        with transaction(self.engine) as db:
            db.execute(log.update().where(log.c.account == "demo").values(digest="0"*64))
        with self.assertRaises(Conflict):
            self.store.read(self.book)
        self.assertEqual(other.read(remote)["version"], 1)

    def test_scheduled_audit_deduplicates_without_settling_or_changing_ledger(self):
        self.assertFalse(self.store.eod_once(self.book))
        self.book.clock = lambda: clock().replace(hour=16)
        before = self.book.read()
        with patch.dict(os.environ, EDGE_EOD_AUDIT="0"):
            self.store.start_eod(self.book)
            self.assertFalse(self.store.read(self.book)["eod_enabled"])
            self.store.stop_eod()
        clients = [self.store, self.open_store()]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertTrue(all(pool.map(lambda c:c.eod_once(self.book), clients)))
        self.assertTrue(self.open_store().eod_once(self.book))
        saved = self.store.read(self.book)
        self.assertEqual(saved["version"], 1)
        self.assertTrue(saved["events"][0]["scheduled"])
        self.assertEqual(saved["summary"]["settled"], 0)
        self.assertEqual(self.book.read(), before)
        self.book.clock = lambda: clock().replace(day=17, hour=16)
        self.assertTrue(self.store.eod_once(self.book))
        monday = self.store.read(self.book)
        self.assertEqual(monday["summary"]["due"], 2)
        self.assertEqual(monday["version"], 2)

    def test_opt_in_thread_checks_immediately_then_stops(self):
        self.book.clock = lambda: clock().replace(hour=16)
        done, once = Event(), self.store.eod_once

        def observed(book):
            outcome = once(book)
            done.set()
            return outcome

        with patch.dict(os.environ, EDGE_EOD_AUDIT="1"), patch.object(self.store, "eod_once", observed):
            self.store.start_eod(self.book)
            try:
                self.assertTrue(done.wait(timeout=15))
                self.assertTrue(self.store.read(self.book)["eod_enabled"])
            finally:
                self.store.stop_eod()
        snapshot = self.store.read(self.book)
        self.assertFalse(snapshot["eod_enabled"])
        self.assertEqual(snapshot["version"], 1)

    def test_scheduled_audit_skips_inactive_holiday_weekend_and_projected_books(self):
        other = PaperStore(self.engine, "public", lambda: clock().replace(hour=16))
        other.start()
        store = self.open_store("public")
        self.assertFalse(store.eod_once(other))
        self.assertEqual(store.read(other)["version"], 0)
        self.submit("holiday", "calendar", holidays=[MONDAY])
        self.book.clock = lambda: clock().replace(day=15, hour=16)
        self.assertFalse(self.store.eod_once(self.book))
        self.book.clock = lambda: clock().replace(day=17, hour=16)
        self.assertFalse(self.store.eod_once(self.book))
        self.submit("projection", "audit", as_of="2025-02-19")
        self.book.clock = lambda: clock().replace(day=18, hour=16)
        self.assertFalse(self.store.eod_once(self.book))
        self.assertEqual(self.store.read(self.book)["version"], 2)

    def test_reconciliation_detects_posting_mismatch_and_blocks_batch(self):
        postings = self.book.postings
        with transaction(self.engine) as db:
            db.execute(postings.update().where(postings.c.account == "demo", postings.c.id == 2)
                       .values(amount=1))
        report = self.submit("discrepancy", "audit")
        self.assertFalse(report["audit"]["ok"])
        self.assertIn("postings", report["audit"]["errors"][0])
        self.assertEqual(report["receipt"]["audit"], report["audit"])
        with self.assertRaises(ValueError):
            self.submit("blocked", "settle", as_of=MONDAY)
        self.assertEqual(len(self.store.read(self.book)["events"]), 1)


class PostTradeApiTests(unittest.TestCase):
    def setUp(self):
        engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "paper.db")
        self.addCleanup(engine.dispose)
        self.book = PaperStore(engine, "demo", clock)
        app = create_app(store=self.book, run_dashboard=False, run_risk_worker=False, run_experiment_worker=False)
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.book.submit("start", tick(1200, 10))
        self.book.submit("buy", order("BUY", 4))
        r = self.client.get(BASE)
        self.assertEqual(r.status_code, 200)
        self.init = r.json()
        self.headers = {"Origin":ORIGIN, "X-Edge-CSRF":self.init["csrf"]}

    def post(self, op, payload, expected=200, key=None):
        headers = self.headers | {"Idempotency-Key":key or uuid4().hex}
        res = self.client.post(f"{BASE}/{op}", json=payload, headers=headers)
        self.assertEqual(res.status_code, expected, res.text[:160])
        return res.json()

    def test_settlement_adjustment_and_normalized_statement(self):
        data = self.client.get(BASE, params={"as_of":MONDAY}).json()
        self.assertEqual(data["summary"]["due"], 1)
        settled = self.post("settle", request(data))
        self.assertEqual(settled["summary"]["settled_cash"], 9995200)
        self.post("settle", request(data), 409)
        action = self.post("action", request(settled, symbol="INFY", kind="DIVIDEND", amount=350))
        self.assertEqual(action["summary"]["settled_cash"], 9996600)
        payload = request(action, csv_text="symbol,qty,amount_inr\nCASH,0,99966.00\nINFY,5,48.00\n")
        mismatch = self.post("statement", payload, key="statement-1")
        self.assertEqual(mismatch["statement"]["differences"][0]["delta_qty"], 1)
        self.assertEqual(mismatch["statement_status"], "MISMATCH")
        self.assertEqual(self.post("statement", payload, key="statement-1")["statement"], mismatch["statement"])
        audited = self.post("audit", request(mismatch))
        self.assertTrue(audited["audit"]["ok"])
        self.assertIsNone(audited["statement"])
        self.assertNotIn("csv_text", str(audited["events"]))
        self.assertEqual(audited["events"][1]["mismatches"], 1)
        self.assertEqual(audited["statement_status"], "MISMATCH")
        self.assertEqual(self.client.get(BASE, params={"as_of":FRIDAY}).status_code, 422)

    def test_adjustment_requires_documented_signed_amount(self):
        for amount, reason in ((0, "No change"), (500, "     "), (-100, "Two\nlines"),
                               (True, "Invalid entry"), (100_000_001, "Too large")):
            self.post("adjust", request(self.init, amount=amount, reason=reason), 422)
        payload = request(self.init, amount=-125, reason="Correct estimated charge")
        first = self.post("adjust", payload, key="correction")
        retry = self.post("adjust", payload, key="correction")
        self.assertEqual(first["summary"]["settled_cash"], 9999875)
        self.assertEqual(first["receipt"], retry["receipt"])
        self.assertEqual(retry["version"], 1)
        self.assertTrue(retry["replayed"])

    def test_posttrade_validation_and_cross_origin_guards(self):
        payload = request(self.init)
        for endpoint in ("action", "settle", "audit", "calendar", "statement", "adjust"):
            path = BASE + "/" + endpoint
            self.assertEqual(self.client.post(path, json=payload).status_code, 403)
            self.assertEqual(self.client.post(path, json=payload, headers=self.headers).status_code, 422)
        self.post("calendar", payload | dict(holidays=["2025-02-29"]), 422)
        self.post("calendar", payload | dict(holidays=[MONDAY]))
        self.post("audit", payload | dict(version=True), 422)
        self.post("audit", payload | dict(as_of="2040-01-01", version=1), 422)
        self.post("statement", payload | dict(csv_text="x"*40_000), 413)
        self.post("action", payload | dict(kind="DIVIDEND", amount=0, symbol="INFY"), 422)
        self.assertEqual(self.client.get(BASE, params={"as_of":""}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
