"""Disposable online SQLite copies, restore gates, stale receipts and financial replay."""
import gc
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from sqlalchemy import text
    import alembic
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install the paper dependencies") from exc

from edgedesk.operations import recovery
from edgedesk.operations.outbox import Outbox
from edgedesk.trading.paper_store import PaperStore, database_engine, transaction


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.vault = self.root / "vault"
        self.enterContext(patch.dict(os.environ, EDGE_BACKUP_DIR=str(self.vault)))
        self.addCleanup(gc.collect)
        self.path = self.root / "test.sqlite3"
        self.engine = database_engine(self.path)
        self.addCleanup(self.engine.dispose)
        self.book = PaperStore(self.engine)
        self.book.start()
        self.cmd = dict(action="order", symbol="INFY", side="BUY", qty=1, kind="MARKET")
        self.assertTrue(self.book.submit("order1", self.cmd)["accepted"])

    def test_restore_duplicate_and_pending_event(self):
        queue = Outbox(self.engine, "demo")
        queue.start()
        self.assertTrue(queue.process_one())
        snapshot = recovery.backup(self.path)
        self.assertTrue(recovery.read_status(self.engine.url)["verified"])
        self.assertTrue(self.book.submit("order2", self.cmd)["accepted"])
        dest = self.root / "new"
        report = recovery.restore(snapshot, target=dest)
        self.assertEqual(report["books"][0]["revision"], 1)
        engine = database_engine(dest / self.path.name)
        self.addCleanup(engine.dispose)
        self.assertFalse(recovery.read_status(engine.url)["verified"])
        restored = PaperStore(engine)
        restored.start()
        self.assertTrue(restored.submit("order1", self.cmd)["replayed"])
        self.assertTrue(restored.reconcile()["ok"])
        self.assertEqual(self.book.read()["revision"], 2)
        with self.assertRaises(ValueError):
            recovery.restore(snapshot, target=dest)

    def test_corruption_and_missing_archive_leave_target_untouched(self):
        snapshot = recovery.backup(self.path)
        blob = snapshot / self.path.name
        raw = blob.read_bytes()
        blob.write_bytes(raw[:-1] + bytes([raw[-1]^1]))
        dest = self.root / "new"
        with self.assertRaisesRegex(ValueError,"checksum"):
            recovery.restore(snapshot, target=dest)
        self.assertFalse(dest.exists())
        blob.unlink()
        self.assertFalse(recovery.read_status(self.engine.url)["verified"])
        with self.assertRaises(ValueError):
            recovery.restore(snapshot, target=dest)
        self.assertFalse(dest.exists())

    def test_source_corruption_never_replaces_verified_receipt(self):
        snapshot = recovery.backup(self.path)
        before = next(self.vault.glob("latest-*.json")).read_bytes()
        with transaction(self.engine) as db:
            db.execute(text("UPDATE edge_paper_postings SET amount=amount+1"))
        with self.assertRaises(ValueError):
            recovery.backup(self.path)
        self.assertEqual(before, next(self.vault.glob("latest-*.json")).read_bytes())
        self.assertTrue(recovery.restore(snapshot)["ok"])

    def test_outbox_integrity_and_untrusted_filename(self):
        snapshot = recovery.backup(self.path)
        manifest = snapshot / "manifest.json"
        data = json.loads(manifest.read_text())
        data["files"][0]["name"] = "../test.sqlite3"
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "file list"):
            recovery.restore(snapshot)
        self.assertFalse(recovery.read_status(self.engine.url)["verified"])
        with transaction(self.engine) as db:
            db.execute(text("UPDATE edge_outbox_events SET fingerprint='bad'"))
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            recovery.backup(self.path)

    def test_multi_account_set_includes_referenced_slots_only(self):
        slot = "f"*32
        with transaction(self.engine) as db:
            db.execute(text("INSERT INTO edge_organizations VALUES ('demo','org','Demo',true)"))
            db.execute(text("INSERT INTO edge_workspace_books VALUES ('demo','org','b','Desk',true,:slot)"),
                       {"slot":slot})
        with self.assertRaises(ValueError):
            recovery.backup(self.path)
        path = self.root/"accounts"/(slot+".sqlite3")
        engine = database_engine(path)
        self.addCleanup(engine.dispose)
        PaperStore(engine).start()
        (path.parent / "unrelated.sqlite3").write_text("unrelated")
        snapshot = recovery.backup(self.path)
        self.assertEqual(recovery.read_status(self.engine.url)["files"],2)
        self.assertFalse((snapshot / "accounts" / "unrelated.sqlite3").exists())
        result = recovery.restore(snapshot, target=self.root/"new")
        self.assertEqual([b["revision"] for b in result["books"]],[1,0])
        self.assertTrue((self.root/"new"/"accounts"/path.name).exists())

    def test_missing_source_never_created(self):
        source = self.root / "missing.sqlite3"
        with self.assertRaises(ValueError):
            recovery.backup(source)
        self.assertFalse(source.exists())

    def test_automated_rehearsal_reports_loss_boundary(self):
        report = recovery.drill()
        self.assertEqual(report["missing_decisions"],1)
        self.assertTrue(report["duplicate_prevented"])
        self.assertEqual(report["indexed"],2)


@unittest.skipUnless(os.getenv("EDGE_TEST_PG")=="1", "Requires local PostgreSQL test role and client tools")
class PostgresRecoveryTests(unittest.TestCase):
    def test_custom_archive_restores_to_isolated_database(self):
        pg = recovery.recovery_pg
        root = Path(self.enterContext(TemporaryDirectory()))
        # Only temporary databases created for this test receive writes.
        source = self.enterContext(pg._new_database(pg.connection(), keep=False))
        self.enterContext(patch.dict(os.environ, EDGE_PG_DATABASE=source.database,
                                     EDGE_BACKUP_DIR=str(root / "vault")))
        engine = database_engine()
        self.addCleanup(engine.dispose)
        book = PaperStore(engine)
        book.start()
        order = dict(action="order", symbol="INFY", side="BUY", qty=1, kind="MARKET")
        self.assertTrue(book.submit("once",order)["accepted"])
        archive = recovery.backup(postgres=True)
        self.assertTrue(book.submit("later",order)["accepted"])
        self.assertTrue(recovery.read_status(engine.url)["verified"])
        with self.assertRaises(ValueError):
            recovery.restore(archive)
        result = recovery.restore(archive, postgres=True)
        self.assertEqual(result["books"][0]["revision"],1)
        self.assertEqual(book.read()["revision"],2)
        self.assertTrue(book.reconcile()["ok"])
