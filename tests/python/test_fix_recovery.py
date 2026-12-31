"""Persistent FIX journal, recovery and reconciliation in disposable books."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from sqlalchemy import delete, func, select, text
    from edgedesk.operations import recovery
    from edgedesk.trading.fix_store import Damaged, Store, frames, private_store
    from edgedesk.trading.paper_store import PaperStore, database_engine, transaction
    from edgedesk.trading.fix_drill import recovery_demo
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install the Paper Desk dependencies") from exc

from edgedesk.trading import fix_gateway as gateway, fix_wire as wire


def message(index, seq=None):
    kind, data, _ = gateway.scenario()[index-1]
    if kind in ("D", "F"):
        data[60] = wire.utc()
    return wire.encode(kind, seq or index, data)


def fill(book):
    book.session.receive(message(1))
    book.session.receive(message(2))


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root/"peer.sqlite3"
        self.store = private_store(self.path)
        self.addCleanup(self.store.engine.dispose)

    def test_reopen_order_aliases_dedup_and_next_sequence(self):
        def replace(book):
            fill(book)
            book.session.receive(wire.encode("G",3,{11:"B2",41:"BUY1",55:"INFY",54:1,60:wire.utc(),
                                                     38:100,40:2,44:"100.00",59:1}))
        saved, _ = self.store.run("one", replace)
        self.store.engine.dispose()
        fresh = private_store(self.path)
        self.addCleanup(fresh.engine.dispose)
        recovered, _ = fresh.run("one", lambda b: None)
        self.assertEqual(recovered.revision, saved.revision)
        self.assertEqual(recovered.session.snapshot(), saved.session.snapshot())
        s = recovered.session
        self.assertIs(s.broker.orders["BUY1"], s.broker.orders["B2"])
        self.assertEqual(s.incoming, 4)
        updated, _ = fresh.run("one", lambda b: b.session.receive(message(3,4)))
        self.assertEqual(updated.session.snapshot()["reconciliation"]["shares"], 50)
        self.assertTrue(updated.session.snapshot()["integrity"]["ok"])
        other, _ = fresh.run("two", lambda b: None)
        self.assertFalse(other.session.broker.matches)
        self.assertNotEqual(other.id, saved.id)

    def test_pending_future_messages_survive_restart_and_reconnect_logon(self):
        def pending(book):
            book.session.receive(message(1))
            book.session.receive(message(3))
            for n in (10,9):
                book.session.receive(wire.encode("0",n))
        self.store.run("tcp", pending)
        saved, replies = self.store.run("tcp", lambda b: b.session.reconnect(message(1,11)))
        self.assertEqual([wire.decode(r)[35] for r in replies], ["A","2"])
        self.assertEqual(saved.session.last_gap, [2,2])
        restored, _ = self.store.run("tcp", lambda b: b.session.receive(wire.replay(message(2))))
        self.assertEqual(restored.session.snapshot()["reconciliation"]["shares"], 50)
        self.assertEqual(restored.session.last_gap,[4,8])
        gap = wire.encode("4",4,{123:"Y",36:9},original=wire.utc())
        end, _ = self.store.run("tcp",lambda b: b.session.receive(gap))
        self.assertEqual(end.session.incoming, 12)
        self.assertFalse(end.session.pending)
        self.assertEqual(end.session.stats["reconnects"], 1)

    def test_transaction_failure_does_not_consume_sequence_or_fill(self):
        initial, _ = self.store.run("tcp", lambda b: b.session.receive(message(1)))
        with transaction(self.store.engine) as db:
            db.execute(text("CREATE TRIGGER interrupt BEFORE UPDATE ON edge_fix_sessions "
                            "BEGIN SELECT RAISE(ABORT,'simulated failure'); END"))
        from sqlalchemy.exc import IntegrityError
        with self.assertRaises(IntegrityError):
            self.store.run("tcp", lambda b: b.session.receive(message(2)))
        with transaction(self.store.engine) as db:
            db.execute(text("DROP TRIGGER interrupt"))
            self.assertEqual(db.scalar(select(func.count()).select_from(frames)), 2)
        self.assertEqual(self.store.revision("tcp"), initial.revision)
        book, _ = self.store.run("tcp", lambda b: b.session.receive(message(2)))
        self.assertEqual(book.session.snapshot()["reconciliation"]["shares"], 40)

    def test_wrong_session_reset_and_corrupted_history_fail_closed(self):
        before, _ = self.store.run("tcp", fill)
        for logon in (message(1), wire.encode("A",3,{98:0,108:30,141:"Y"}),
                      wire.encode("A",3,{98:0,108:30},sender="OTHER")):
            with self.assertRaises(wire.ProtocolError):
                self.store.run("tcp", lambda b: b.session.reconnect(logon))
        self.assertEqual(self.store.revision("tcp"),before.revision)
        with transaction(self.store.engine) as db:
            db.execute(delete(frames).where(frames.c.ordinal==2))
        with self.assertRaises(Damaged):
            self.store.run("tcp", lambda b: b.reset())
        self.assertEqual(self.store.revision("tcp"),before.revision)

    def test_reset_separates_archived_epochs_and_restarts_numbering(self):
        first, _ = self.store.run("one", fill)
        self.store.run("one", lambda b:b.reset())
        second, _ = self.store.run("one", fill)
        self.assertNotEqual(first.epoch, second.epoch)
        with transaction(self.store.engine,False) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(frames)),10)
        latest, _ = self.store.run("one", lambda b:None)
        self.assertEqual(latest.session.snapshot()["reconciliation"]["shares"],40)

    def test_backup_restore_and_standalone_database_guard(self):
        path = self.root/"paper.sqlite3"
        engine = database_engine(path)
        self.addCleanup(engine.dispose)
        PaperStore(engine).start()
        with self.assertRaises(ValueError):
            private_store(path)
        before, _ = Store(engine,"demo").run("one", fill)
        from unittest.mock import patch
        with patch.dict(os.environ, EDGE_BACKUP_DIR=str(self.root/"vault")):
            archive = recovery.backup(path)
            recovery.restore(archive, target=self.root/"restored")
        copy = database_engine(self.root/"restored"/path.name)
        self.addCleanup(copy.dispose)
        after, _ = Store(copy,"demo").run("one", lambda b:None)
        self.assertEqual(before.session.snapshot(),after.session.snapshot())
        with transaction(copy) as db:
            db.execute(text("UPDATE edge_fix_sessions SET digest='bad'"))
        with self.assertRaises(Damaged):
            recovery.inspect_book(copy)

    def test_eof_recovers_missing_report_without_duplicate_money(self):
        result = asyncio.run(asyncio.wait_for(recovery_demo(), timeout=20))
        self.assertEqual(result["before"]["exceptions"], 1)
        self.assertEqual(result["replayed"], [4,5,4])
        self.assertEqual(result["reconciliation"]["exceptions"], 0)
        self.assertEqual(result["reconciliation"]["duplicates"], 1)
        self.assertEqual(result["summary"]["available"], 9500000)
        self.assertEqual(result["summary"]["reserved"], 0)

    def test_independent_drop_copy_tcp_resume_and_rejection(self):
        from edgedesk.trading import fix_subscriber

        async def exercise():
            def raw(kind,seq,fields):
                return wire.encode(kind,seq,fields,sender="DROP",target="VENUE")

            async def read(reader):
                return wire.decode(await asyncio.wait_for(wire.read_frame(reader),5))

            async with await fix_subscriber.listen(self.store) as server:
                async def connect(after):
                    reader,writer = await asyncio.open_connection("127.0.0.1",server.sockets[0].getsockname()[1])
                    writer.write(raw("A",1,{98:0,108:30,9001:after}))
                    self.assertEqual((await read(reader))[35],"A")
                    return reader,writer

                reader,writer = await connect(0)
                saved,_ = self.store.run("tcp",fill)
                first = await read(reader)
                self.assertEqual((first[34],first[9001],first[32],first[17]),("2","1","40","E000002"))
                writer.write(raw("2",2,{7:2,16:2}))
                duplicate = await read(reader)
                self.assertEqual(duplicate[43],"Y")
                self.assertEqual(wire.payload(first),wire.payload(duplicate))
                writer.write(raw("D",3,gateway.scenario()[1][1]))
                self.assertEqual((await read(reader))[35],"5")
                writer.close()
                await writer.wait_closed()
                self.assertEqual(self.store.revision("tcp"),saved.revision)
                self.store.run("tcp",lambda b:b.session.receive(wire.encode("U3",3,{
                    11:"C",150:"G",19:"E000002",31:"99.95",32:40,58:"Price error"})))
                reader,writer = await connect(1)
                correction = await read(reader)
                self.assertEqual((correction[150],correction[19],correction[9001]),("G","E000002","2"))
                writer.write(raw("5",2,{}))
                self.assertEqual((await read(reader))[35],"5")
                writer.close()
                await writer.wait_closed()
        asyncio.run(asyncio.wait_for(exercise(),20))
