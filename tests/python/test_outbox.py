"""Test transactional publication, retry and independent audit on disposable databases."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

try:
    import alembic
    from sqlalchemy import create_engine, event, select
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.schema import CreateSchema, DropSchema
except ImportError as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for outbox tests") from exc

from edgedesk.operations.outbox import Outbox, OutboxWorker, enqueue
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction
from edgedesk.settlement.posttrade_store import PostTradeStore


class OutboxStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name,"postgresql")
            schema = "test_outbox_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema, cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            self.engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "paper.db")
        self.addCleanup(self.engine.dispose)
        self.paper = PaperStore(self.engine)
        self.paper.start()
        self.now = time.time() + 30
        self.box = self.store()
        self.assertTrue(self.box.process_one())  # The opening capital event.
        self.before = self.box.overview()
        self.assertEqual(self.before["cash"], {"paper":10_000_000,"settlement":0})

    def store(self, source="demo"):
        box = Outbox(self.engine, source, clock=lambda:self.now, lease_seconds=10, max_attempts=3,
                     retry_seconds=2)
        box.start()
        return box

    def publish(self, ref="1", delta=500, trace="test-trace", source="demo"):
        with transaction(self.engine) as db:
            return enqueue(db, source, "settlement.adjust", ref,
                           dict(book="settlement",cash_delta=delta), trace_id=trace, actor="operator")

    def test_publisher_one_insert_and_rollback_of_both_financial_books(self):
        calls = []

        def track(conn, cursor, sql, params, context, executemany):
            calls.append(sql.lower())

        with transaction(self.engine) as db:
            event.listen(db, "before_cursor_execute", track)
            eid = enqueue(db, "demo", "audit.checked", "A", dict(revision=0))
            event.remove(db, "before_cursor_execute", track)
        self.assertEqual(len(calls), 1)
        self.assertIn("insert into edge_outbox_events",calls[0])
        with self.assertRaises(IntegrityError), transaction(self.engine) as db:
            enqueue(db, "demo", "audit.checked", "A", dict(revision=1))
        self.assertEqual(self.box.detail(eid)["payload"], {"revision":0})
        original = self.paper.read()
        delivery = PostTradeStore(self.engine, "demo")
        delivery.start()
        initial = delivery.read(self.paper)
        cmd = dict(action="order",symbol="INFY",side="BUY",kind="MARKET",qty=1)
        params = dict(revision=0, version=0, as_of=initial["as_of"], amount=-450, reason="Test service fee")
        with patch("edgedesk.operations.outbox.enqueue", side_effect=RuntimeError("Simulated outage")):
            with self.assertRaises(RuntimeError):
                self.paper.submit("buy", cmd)
            with self.assertRaises(RuntimeError):
                delivery.submit(self.paper, "correct", "adjust", params)
        self.assertEqual(self.paper.read(), original)
        self.assertEqual(delivery.read(self.paper), initial)
        self.assertEqual(self.box.overview()["total"], self.before["total"]+1)
        delivery.submit(self.paper, "correct", "adjust", params)
        delivery.submit(self.paper, "correct", "adjust", params)
        self.paper.submit("buy",cmd)
        self.paper.submit("buy",cmd)
        self.assertTrue(self.box.process_one())
        self.assertTrue(self.box.process_one())
        self.assertTrue(self.box.process_one())
        self.assertFalse(self.box.process_one())
        cash = self.box.overview()["cash"]
        self.assertEqual(cash["paper"],self.paper.read()["account"]["summary"]["cash"])
        self.assertEqual(cash["settlement"],-450)

    def test_crash_between_consumer_commit_and_ack_then_late_worker(self):
        original = self.paper.read()
        eid = self.publish(delta=-50_000)
        first = self.box.claim()
        self.assertFalse(self.box.ack(first))
        self.assertTrue(self.box.project(first))
        self.assertTrue(self.box.project(first))  # Repeat within the same claim.
        current = self.box.detail(eid)
        self.assertTrue(current["indexed"])
        self.assertIsNone(current["delivered"])
        self.assertEqual(current["status"],"processing")
        self.assertNotIn(first.token,json.dumps(current))
        restarted = self.store()
        self.assertIsNone(restarted.claim())
        self.now += 10
        self.assertFalse(self.box.ack(first))
        second = restarted.claim()
        self.assertNotEqual(first.token,second.token)
        self.assertFalse(self.box.project(first))
        self.assertFalse(self.box.fail(first))
        self.assertFalse(restarted.ack(second))
        self.assertTrue(restarted.project(second))
        self.assertFalse(self.box.ack(first))
        self.assertTrue(restarted.ack(second))
        self.assertFalse(self.box.fail(second))
        detail = self.box.detail(eid)
        self.assertEqual((detail["recoveries"],detail["duplicates"],detail["deliveries"]),(1,1,1))
        self.assertEqual(detail["status"],"delivered")
        self.assertEqual(restarted.overview()["cash"]["settlement"],-50_000)
        self.assertEqual(restarted.overview()["indexed"], self.before["indexed"]+1)
        self.assertEqual(self.paper.read(),original)

    def test_retry_schedule_dead_letter_and_replay_never_double_apply(self):
        eid = self.publish()
        with self.assertRaises(Conflict):
            self.box.retry(eid,"admin","Not yet")
        with patch.object(self.box, "project", side_effect=RuntimeError("PRIVATE driver detail")):
            for delay in (2,4):
                self.assertTrue(self.box.process_one())
                self.assertFalse(self.box.process_one())
                self.assertEqual(self.box.detail(eid)["next_attempt"],self.now + delay)
                self.now += delay
            self.assertTrue(self.box.process_one())
        row = self.box.detail(eid)
        self.assertEqual(row["status"], "dead")
        self.assertNotIn("PRIVATE",json.dumps(row))
        self.assertFalse(row["indexed"])
        self.assertFalse(self.box.process_one())
        retry = self.box.retry(eid, "admin", "Storage restored", key="first")
        self.assertFalse(retry["replayed"])
        self.assertEqual(retry["attempts"],0)
        self.assertTrue(self.box.process_one())
        self.assertTrue(self.box.retry(eid, "admin", "Storage restored", key="first")["replayed"])
        with self.assertRaises(Conflict):
            self.box.replay(eid,"admin","Other request",key="first")
        with self.assertRaises(ValueError):
            self.box.replay(eid,"admin","  ")
        again = self.box.replay(eid,"risk","Verify projection",key="second")
        self.assertTrue(again["indexed"])
        self.assertEqual(again["status"],"pending")
        self.assertTrue(self.box.process_one())
        self.assertTrue(self.box.replay(eid,"risk","Verify projection",key="second")["replayed"])
        final = self.box.detail(eid)
        self.assertEqual(final["total_attempts"],5)
        self.assertEqual(final["deliveries"],2)
        self.assertEqual(final["duplicates"],1)
        manual = [a["actor"] for a in final["actions"] if a["actor"]]
        self.assertEqual(manual, ["risk","admin"])
        self.assertEqual(self.box.overview()["cash"]["settlement"],500)

    def test_worker_crash_limit_and_resumption_with_other_events(self):
        eid = self.publish()
        for i in range(3):
            lost = self.box.claim()
            self.assertEqual(lost.attempts, i+1)
            self.now += 11
        other = self.publish("2",delta=900)
        self.assertTrue(self.box.process_one())
        self.assertEqual(self.box.detail(eid)["status"], "dead")
        self.assertEqual(self.box.detail(other)["status"], "delivered")
        self.assertEqual(self.box.overview()["cash"]["settlement"],900)

    def test_concurrent_delivery_and_manual_replay(self):
        eid = self.publish()
        boxes = [self.box,self.store(),self.store(),self.store()]
        ready = Barrier(len(boxes))

        def deliver(box):
            ready.wait(timeout=60)
            return box.process_one()

        def replay(box):
            ready.wait(timeout=60)
            return box.replay(eid, "risk", "Review duplicate", key="shared")["replayed"]

        with ThreadPoolExecutor(max_workers=len(boxes)) as pool:
            self.assertEqual(sum(pool.map(deliver,boxes)),1)
            self.assertEqual(sum(pool.map(replay,boxes)),3)
            self.assertEqual(sum(pool.map(deliver,boxes)),1)
        status = self.box.overview()
        self.assertEqual(status["cash"]["settlement"],500)
        self.assertEqual((status["duplicates"],status["indexed"]),(1,2))

    def test_paging_filters_and_source_isolation(self):
        one = self.publish("1")
        other_paper = PaperStore(self.engine,"public")
        other_paper.start()
        other = self.store("public")
        foreign = self.publish("1",source="public")
        two = self.publish("2",trace="another")
        three = self.publish("3")
        top = self.box.list_events(limit=2)
        self.assertEqual([r["event_id"] for r in top["items"]], [three,two])
        self.assertTrue(top["has_more"])
        lower = self.box.list_events(before=top["next_before"],after=self.before["cursor"])
        self.assertEqual([r["event_id"] for r in lower["items"]], [one])
        self.assertFalse(lower["has_more"])
        matches = self.box.list_events(kind="settlement.adjust",status="pending",trace_id="test-trace")
        self.assertEqual([r["event_id"] for r in matches["items"]],[three,one])
        self.assertEqual(len(other.list_events()["items"]),2)
        with self.assertRaises(LookupError):
            self.box.detail(foreign)
        with self.assertRaises(LookupError):
            other.replay(one, "operator", "Wrong workspace")
        for query in (dict(limit=0),dict(limit=101),dict(status="missing"),dict(after=-1)):
            with self.assertRaises(ValueError):
                self.box.list_events(**query)
        with self.assertRaises(ValueError):
            Outbox(self.engine,"demo",lease_seconds=0)

    def test_tamper_detection_and_no_secret_metadata(self):
        for bad in [dict(secret="private"),dict(access_token="private"),dict(raw={"email":"a"}),
                    dict(book="approval",cash_delta=1),dict(book="paper",cash_delta=1.0),
                    dict(book="paper",cash_delta=True)]:
            with self.assertRaises(ValueError), transaction(self.engine) as db:
                enqueue(db,"demo","paper.other",1,bad)
        eid = self.publish()
        with transaction(self.engine) as db:
            db.execute(self.box.events.update().where(self.box.events.c.event_id == eid)
                       .values(payload=dict(book="settlement",cash_delta=5_000_000)))
        self.assertTrue(self.box.process_one())
        self.assertEqual(self.box.detail(eid)["status"],"retry")
        self.assertIn("integrity",self.box.detail(eid)["last_error"])
        self.assertFalse(self.box.detail(eid)["integrity"])
        self.assertEqual(self.box.detail(eid)["payload"],{})
        self.assertEqual(self.box.overview()["cash"]["settlement"],0)

    def test_worker_heartbeat_start_stop_and_idle_sqlite(self):
        eid = self.publish()
        worker = OutboxWorker(self.box,interval=.25)
        idle = Event()
        process = self.box.process_one

        def observe():
            result = process()
            if not result:
                idle.set()
            return result

        self.assertFalse(self.box.overview()["worker"]["enabled"])
        with patch.object(self.box,"process_one",side_effect=observe):
            worker.start()
            try:
                self.assertTrue(idle.wait(timeout=30))
                self.assertTrue(worker.is_alive())
                self.assertEqual(self.box.detail(eid)["status"],"delivered")
                self.assertEqual(self.box.overview()["worker"]["heartbeat"],self.now)
            finally:
                worker.stop()
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.box.overview()["worker"]["enabled"])
        if self.engine.dialect.name == "sqlite":
            statements = []

            def capture(conn, cursor, sql, params, context, executemany):
                statements.append(sql)

            event.listen(self.engine,"before_cursor_execute",capture)
            try:
                self.assertFalse(self.box.process_one())
            finally:
                event.remove(self.engine,"before_cursor_execute",capture)
            self.assertNotIn("BEGIN IMMEDIATE",statements)


if __name__ == "__main__":
    unittest.main()
