"""Private replay archive concurrency and restart checks in disposable accounts."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from uuid import uuid4

try:
    import alembic
    from fastapi import HTTPException
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.schema import CreateSchema, DropSchema
except ImportError as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt to test replay storage") from exc

from edgedesk.backtesting import market_replay
from edgedesk.market import research
from edgedesk.trading.paper_store import PaperStore, database_engine, transaction
from edgedesk.backtesting.replay_api import Open, ReplayLibrary


class SharedFeedTests(unittest.TestCase):
    def test_share_normalized_candles_only(self):
        home, child = ReplayLibrary(None, "public"), ReplayLibrary(None, "public")
        child.share_feed(home.scanner_feed)
        with self.assertRaises(ValueError):
            ReplayLibrary(None, "kite").share_feed(home.scanner_feed)
        cutoff = datetime.max.replace(tzinfo=research.IST)
        home.observe("INFY", research.demo("INFY"), cutoff)
        day = max(child.feed["INFY"])
        token = child.load(Open(source="feed", symbol="INFY", day=day))["session"]
        bars = child.resolve(token)["bars"]
        self.assertEqual(bars, home.feed["INFY"][day])
        self.assertIsNot(bars[0], home.feed["INFY"][day][0])
        with self.assertRaises(HTTPException):
            home.resolve(token)
        private = home.pin("csv", "INFY", day, bars)["session"]
        with self.assertRaises(HTTPException):
            child.resolve(private)
        child.observe("INFY", [], cutoff)
        self.assertIn(day, home.feed["INFY"])
        home.observe("INFY", [], cutoff)
        self.assertFalse(child.feed["INFY"])
        self.assertEqual(len(child.resolve(token)["bars"]), 75)


class ReplayStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_replay_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options": "-csearch_path=" + schema})
        else:
            folder = self.enterContext(TemporaryDirectory())
            self.engine = database_engine(Path(folder) / "replay.sqlite3")
        self.addCleanup(self.engine.dispose)
        self.paper = PaperStore(self.engine, "demo")
        self.paper.start()
        self.before = self.paper.read()
        self.library = self.open_library("demo")
        self.session = self.library.load(Open(source="demo", symbol="RELIANCE", day="2025-02-14"))
        self.tape = self.library.resolve(self.session["session"])
        self.plan = dict(cursor=30, model="manual", quantity=10,
                         settings=market_replay.DEFAULTS.copy(), stress=market_replay.STRESS.copy(),
                         commands=[market_replay.order(3, "BUY", 8), market_replay.order(12, "SELL", 3)])
        self.result = market_replay.frame(self.tape["bars"], **self.plan)

    def tearDown(self):
        self.assertEqual(self.paper.read(), self.before)
        self.assertTrue(self.paper.reconcile()["ok"])

    def open_library(self, source):
        library = ReplayLibrary(self.engine, source)
        library.start()
        return library

    def test_concurrent_identical_saves_create_one_row(self):
        # Distinct library instances rule out accidental reliance on a Python lock.
        clients = [self.library, self.open_library("demo")]
        ready = Barrier(4)

        def submit(index):
            tape, plan = deepcopy((self.tape, self.plan))
            result = market_replay.frame(tape["bars"], **plan)
            ready.wait(timeout=30)
            return clients[index % len(clients)].save(tape, plan, result)["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            keys = list(pool.map(submit, range(4)))
        self.assertEqual(len(set(keys)), 1)
        with transaction(self.engine, False) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(self.library.runs)), 1)
        archived, = self.library.archive()
        self.assertEqual((archived["id"], archived["summary"]), (keys[0], self.result["summary"]))
        self.assertNotIn("bars", archived)
        self.assertNotIn("plan", archived)

        # A genuinely different order should still produce a new run.
        edited = deepcopy(self.plan)
        edited["commands"][0]["qty"] += 1
        result = market_replay.frame(self.tape["bars"], **edited)
        new = self.library.save(self.tape, edited, result)
        self.assertNotEqual(new["id"], keys[0])
        self.assertEqual([r["id"] for r in self.library.archive()], [new["id"], keys[0]])

    def test_same_tape_and_commands_in_separate_namespaces(self):
        first = self.library.save(self.tape, self.plan, self.result)["id"]
        other_paper = PaperStore(self.engine, "public")
        other_paper.start()
        before = other_paper.read()
        other = self.open_library("public")
        self.assertEqual(other.archive(), [])
        with self.assertRaises(HTTPException) as unavailable:
            other.restore(first)
        self.assertEqual(unavailable.exception.status_code, 404)
        second = other.save(self.tape, self.plan, self.result)["id"]
        self.assertNotEqual(first, second)
        self.assertEqual([r["id"] for r in other.archive()], [second])
        self.assertEqual([r["id"] for r in self.library.archive()], [first])
        with self.assertRaises(HTTPException) as unavailable:
            self.library.restore(second)
        self.assertEqual(unavailable.exception.status_code, 404)
        self.assertEqual(other_paper.read(), before)

    def test_new_service_recovers_saved_plan_but_not_session_tokens(self):
        self.assertEqual(self.library.archive(), [])
        receipt = self.library.save(self.tape, self.plan, self.result)
        self.engine.dispose()
        restarted = PaperStore(self.engine, "demo")
        restarted.start()
        library = self.open_library("demo")
        with self.assertRaises(HTTPException) as expired:
            library.resolve(self.session["session"])
        self.assertEqual(expired.exception.status_code, 404)
        restored = library.restore(receipt["id"])
        self.assertNotEqual(restored["session"], self.session["session"])
        self.assertEqual(restored["plan"], self.plan)
        tape = library.resolve(restored["session"])
        self.assertEqual(tape, self.tape)
        replayed = market_replay.frame(tape["bars"], **restored["plan"])
        self.assertEqual(replayed, self.result)
        self.assertEqual(library.save(tape, restored["plan"], replayed), receipt)
        self.assertEqual(len(library.archive()), 1)
        self.assertEqual(restarted.read(), self.before)


if __name__ == "__main__":
    unittest.main()
