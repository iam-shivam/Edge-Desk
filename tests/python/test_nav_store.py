"""SQL boundaries for account-scoped NAV snapshots and reproducible performance."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
import unittest
from uuid import uuid4

from tests.python.test_cases import CaseFixture
from edgedesk.accounts.identity_store import Forbidden
from edgedesk.settlement.entitlements import HEADER
from edgedesk.settlement.nav_store import NavStore
from edgedesk.settlement.servicing_store import ServicingStore
from edgedesk.trading.paper_store import Conflict


def request(view, price=10_100):
    versions = {k:view[k] for k in ("today", "revision", "version", "action_version", "snapshot_version")}
    return dict(versions, marks={"INFY":price})


def attach(cases):
    service = ServicingStore(cases.book, cases.settlement, cases.identity, cases)
    service.start()
    return service, NavStore(service)


class NavStoreTests(CaseFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.service, self.nav = attach(self.store)
        for cmd in (dict(action="tick", price=10_000, volume=10),
                    dict(action="order", side="BUY", kind="MARKET", qty=10)):
            self.assertTrue(self.store.book.submit(uuid4().hex, dict(cmd, symbol="INFY"))["accepted"])
        self.before = self.store.book.read()
        self.view = self.nav.listing(self.admin)
        self.body = request(self.view)

    def test_preview_and_same_day_replacement_preserve_original_evidence(self):
        preview = self.nav.preview(self.admin, self.body)
        self.assertEqual(preview["report"]["nav"], 10_001_000)
        self.assertEqual(self.nav.listing(self.audit)["history"], [])
        self.nav.save(self.admin, "first", self.body)
        initial = self.nav.listing(self.audit)
        first, = initial["history"]
        self.assertEqual(first["actor"], self.admin["username"])
        self.assertEqual(first["nav"], preview["report"]["nav"])
        with self.assertRaises(Conflict):
            self.nav.save(self.risk, "stale", self.body)
        amended = request(initial, 10_200)
        self.nav.save(self.risk, "replacement", amended)
        replacement, = self.nav.listing(self.audit)["history"]
        self.assertNotEqual(first["id"], replacement["id"])
        self.assertEqual(replacement["nav"], 10_002_000)
        self.assertEqual(replacement["performance"]["start_nav"], 10_000_000)
        _, reopened = attach(self.store)
        old = reopened.detail(self.audit, first["id"])
        self.assertEqual(old["report"]["nav"], first["nav"])
        self.assertEqual(old["report"]["positions"][0]["mark"], 10_100)
        self.assertTrue(reopened.save(self.admin, "first", self.body)["replayed"])
        with self.assertRaises(Conflict):
            reopened.save(self.admin, "first", amended)
        self.assertEqual(reopened.listing(self.audit)["history"], [replacement])
        self.assertEqual(self.store.book.read(), self.before)
        self.assertFalse(self.store.settlement.read(self.store.book)["events"])

    def test_prior_date_linkage_uses_last_saved_mark(self):
        self.nav.save(self.admin, "first", self.body)
        new = self.nav.listing(self.admin)
        self.nav.save(self.risk, "update", request(new, 10_200))
        self.now += timedelta(days=3)
        current = self.nav.listing(self.admin)
        self.nav.save(self.admin, "nextday", request(current, 10_050))
        latest, prior = self.nav.listing(self.audit)["history"]
        self.assertEqual([latest["as_of"], prior["as_of"]], ["2025-02-17", "2025-02-14"])
        self.assertEqual(latest["performance"]["start_date"], prior["as_of"])
        self.assertEqual(latest["performance"]["start_nav"], prior["nav"])
        self.assertEqual(latest["performance"]["pnl"], -1_500)
        self.assertEqual(latest["performance"]["total_return_pct"], 0.005)
        full = self.nav.detail(self.audit, latest["id"])["report"]
        self.assertEqual(full["performance"]["attribution"][0]["pnl"], -1_500)

    def test_book_and_action_drift_invalidate_stale_preview(self):
        with self.assertRaises(Conflict):
            self.nav.save(self.admin, "previous-day", dict(self.body, today="2025-02-13"))
        self.store.book.submit("quote", dict(action="tick", symbol="INFY", price=10_060, volume=10))
        with self.assertRaises(Conflict):
            self.nav.save(self.admin, "outdated", self.body)
        revised = request(self.nav.listing(self.admin))
        csv = ",".join(HEADER) + "\nFEB01,INFY,DIVIDEND,2025-02-14,2025-02-17,2025-02-17,2025-02-18,5.00,,\n"
        self.service.command(self.admin, "announcement", "import", None, dict(csv_text=csv))
        with self.assertRaises(Conflict):
            self.nav.save(self.admin, "unseen", revised)
        self.assertFalse(self.nav.listing(self.audit)["history"])

    def test_role_separation_and_account_isolation(self):
        for actor in (self.trader, self.audit):
            self.assertFalse(self.nav.listing(actor)["can_save"])
            with self.assertRaises(Forbidden):
                self.nav.save(actor, "denied", self.body)
        with self.assertRaises(Forbidden):
            self.nav.listing(self.analyst)
        self.nav.save(self.admin, "ok", self.body)
        record, = self.nav.listing(self.audit)["history"]
        sibling, users = self.open("public")
        _, other = attach(sibling)
        self.assertFalse(other.listing(users[0])["history"])
        with self.assertRaises(LookupError):
            other.detail(users[0], record["id"])
        with self.assertRaises(Forbidden):
            self.nav.detail(self.analyst, record["id"])

    def test_concurrent_retries_do_not_duplicate_snapshot(self):
        ready = Barrier(2)

        def save(_):
            ready.wait(timeout=30)
            return self.nav.save(self.admin, "retry", self.body)["replayed"]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(save, range(2))), [True, False])
        self.assertEqual(len(self.nav.listing(self.audit)["history"]), 1)
        self.assertEqual(self.store.book.read(), self.before)
