"""Local tests for persistent team budgets, transaction rollback and concurrent admission."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from uuid import uuid4

try:
    import alembic
    import fastapi
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.schema import CreateSchema, DropSchema
except ImportError as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for team quota tests") from exc

from edgedesk.backtesting.experiment_store import ExperimentStore
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction
from edgedesk.accounts.quota_store import DEFAULTS, QuotaExceeded, QuotaStore
from edgedesk.backtesting.replay_api import Open, ReplayLibrary
from edgedesk.backtesting import replay_data
from edgedesk.market.research import IST
from edgedesk.risk.risk_store import RiskStore


class QuotaStoreTests(unittest.TestCase):
    def setUp(self):
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name,"postgresql")
            schema = "test_quotas_" + uuid4().hex
            with admin.begin() as db:
                db.execute(CreateSchema(schema))

            def cleanup():
                with admin.begin() as db:
                    db.execute(DropSchema(schema,cascade=True))
                admin.dispose()

            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path=" + schema})
        else:
            self.engine = database_engine(Path(self.enterContext(TemporaryDirectory())) / "quotas.db")
        self.addCleanup(self.engine.dispose)
        self.now = datetime(2026,1,6,23,59,58,500000,tzinfo=IST).timestamp()
        self.paper = PaperStore(self.engine)
        self.paper.start()
        self.store = self.open()
        self.admin, self.auditor, self.trader = self.members(self.store)
        self.uid = self.admin["id"]

    def open(self, source="demo"):
        store = QuotaStore(self.engine,source,clock=lambda:self.now)
        store.start()
        return store

    def members(self, store):
        # Non-login principals. The application verifies the session before consuming.
        realm = store.users.metadata.tables["edge_identity_realms"]
        with transaction(self.engine) as db:
            db.execute(realm.insert().values(account=store.source))
            members = []
            for role in ("admin","auditor","trader"):
                result = db.execute(store.users.insert().values(
                    account=store.source, username=role, password_hash="unusable",
                    role=role, enabled=True, created=self.now))
                members.append(dict(id=result.inserted_primary_key[0],role=role,username=role))
            return members

    def limits(self, **changes):
        old = self.store.overview(self.admin)
        return self.store.update(self.admin,uuid4().hex,old["version"],old["limits"] | changes,"Test adjustment")

    def risk(self):
        risk = RiskStore(self.engine,"demo",clock=lambda:self.now,max_attempts=1)
        risk.quota = self.store
        risk.start()
        return risk

    @staticmethod
    def save(risk, key):
        return risk.save(key,dict(portfolio_id=None,expected_version=0,name="Testing",payload={"value":1}))

    def test_fixed_windows_restart_and_source_isolation(self):
        self.limits(credential_rpm=1,account_rpm=3)
        self.assertEqual(self.store.consume(self.uid)["remaining"], 0)
        with self.assertRaises(QuotaExceeded) as denied:
            self.open().consume(self.uid)
        self.assertEqual((denied.exception.scope,denied.exception.retry_after),("credential",2))
        self.assertEqual(self.store.consume(self.uid,1)["account"],2)
        self.assertEqual(self.store.consume(self.uid,2)["account"],3)
        with self.assertRaises(QuotaExceeded) as account:
            self.store.consume(self.uid,3)
        self.assertEqual(account.exception.scope,"account")
        PaperStore(self.engine,"public").start()
        other = self.open("public")
        self.assertEqual(other.consume(self.uid)["account"],1)
        self.now += 1.5
        self.assertEqual(self.store.overview(self.admin)["requests"]["account"],0)
        self.assertEqual(self.store.consume(self.uid,3)["account"],1)
        buckets = self.store.buckets
        with transaction(self.engine,False) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(buckets).where(
                buckets.c.account == "demo")),1)
        self.assertEqual(self.open().overview(self.admin)["limits"]["credential_rpm"],1)

    def test_rate_limits_are_atomic_across_workers_and_bounded(self):
        self.limits(credential_rpm=2,account_rpm=3)
        peers = [self.store,self.open()]
        start = Barrier(4)

        def consume(index):
            start.wait(timeout=60)
            try:
                return peers[index%2].consume(self.uid,7)
            except QuotaExceeded:
                return None

        with ThreadPoolExecutor(4) as pool:
            result = list(pool.map(consume,range(4)))
        self.assertEqual(sorted(item["account"] for item in result if item),[1,2])
        self.store.consume(self.uid)
        for index in range(10,17):
            with self.assertRaises(QuotaExceeded):
                self.store.consume(self.uid,index)
        with transaction(self.engine,False) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(self.store.buckets)),2)
        self.assertEqual(self.store.overview(self.admin)["requests"]["account"],3)

    def test_versioned_admin_changes_keep_spend_and_redact_history(self):
        self.store.consume(self.uid)
        edited = dict(DEFAULTS,account_rpm=1)
        cmd = (self.admin,"save-settings",0,edited,"Restrict calls")
        self.assertFalse(self.store.update(*cmd)["replayed"])
        self.assertTrue(self.open().update(*cmd)["replayed"])
        with self.assertRaises(QuotaExceeded):
            self.store.consume(self.uid)
        with self.assertRaises(Conflict):
            self.store.update(self.admin,"save-settings",0,DEFAULTS,"Different")
        with self.assertRaises(Conflict):
            self.store.update(self.admin,"new",0,DEFAULTS,"Stale review")
        with self.assertRaises(ValueError):
            self.limits(active_jobs=0)
        for denied in (self.trader,self.auditor,dict(self.admin,key_id=7)):
            with self.assertRaises(PermissionError):
                self.store.update(denied,"deny",1,DEFAULTS,"Request change")
        self.assertEqual(self.store.overview(self.trader)["history"],[])
        self.assertEqual(self.store.overview(dict(self.admin,key_id=7))["history"],[])
        change, = self.store.overview(self.auditor)["history"]
        self.assertEqual((change["before"],change["after"]),(DEFAULTS,edited))
        self.assertEqual(self.limits(account_rpm=5)["version"],2)
        self.assertEqual(self.store.consume(self.uid)["account"],2)

    def test_rollback_and_daily_reset_at_ist_midnight(self):
        self.limits(daily_jobs=1)
        with self.assertRaises(RuntimeError), transaction(self.engine) as db:
            self.store.admit(db,"risk")
            raise RuntimeError("Simulate a failed job insert")
        with transaction(self.engine) as db:
            self.store.admit(db,"replay")
        with self.assertRaises(QuotaExceeded) as denied, transaction(self.engine) as db:
            self.store.admit(db,"experiment")
        self.assertEqual((denied.exception.scope,denied.exception.retry_after),("daily",2))
        self.assertEqual(self.open().overview(self.admin)["daily"]["replay"],1)
        self.now += 1.5
        status = self.store.overview(self.admin)["daily"]
        self.assertEqual((status["day"],status["used"]),("2026-01-07",0))
        with transaction(self.engine) as db:
            self.store.admit(db,"risk")
        self.assertEqual(self.store.overview(self.admin)["daily"]["risk"],1)

    def test_risk_retry_and_experiment_share_one_slot(self):
        self.limits(active_jobs=1,daily_jobs=2)
        risk = self.risk()
        first = self.save(risk,"first")
        self.assertEqual(self.save(risk,"first"),first)
        exp = ExperimentStore(self.engine, "demo",clock=lambda:self.now)
        exp.quota = self.store
        exp.start()
        days = list(replay_data.demo("INFY").items())[:5]
        args = ("trial","Run one",dict(symbols=["INFY"],train=3,test=2),lambda:{"INFY":dict(days)})
        with self.assertRaises(QuotaExceeded) as full:
            exp.enqueue(*args)
        self.assertEqual(full.exception.scope,"active")
        self.assertEqual(exp.recent(),[])
        self.assertEqual(self.store.overview(self.admin)["daily"]["used"],1)
        risk.fail(risk.claim())
        run = exp.enqueue(*args)
        self.assertEqual(exp.enqueue(*args),run)
        with self.assertRaises(QuotaExceeded):
            risk.retry(first["job_id"])
        exp.control("stop",run["id"],"cancel")
        risk.retry(first["job_id"])
        with self.assertRaises(QuotaExceeded):
            exp.control("queue",run["id"],"retry")
        risk.complete(risk.claim(),{"ok":True})
        exp.control("queue",run["id"],"retry")
        self.assertEqual(self.store.overview(self.admin)["daily"]["used"],2)
        with self.assertRaises(QuotaExceeded) as denied:
            exp.control("fresh",run["id"],"rerun")
        self.assertEqual(denied.exception.scope,"daily")

    def test_retry_race_allows_one_slot(self):
        self.limits(active_jobs=2,daily_jobs=2)
        risk = self.risk()
        ids = [self.save(risk,str(i))["job_id"] for i in range(2)]
        for _ in ids:
            risk.fail(risk.claim())
        self.limits(active_jobs=1)
        ready = Barrier(2)

        def enqueue(job):
            ready.wait(timeout=60)
            try:
                return risk.retry(job)
            except QuotaExceeded:
                return None

        with ThreadPoolExecutor(2) as pool:
            retries = list(pool.map(enqueue,ids))
        self.assertEqual(sum(result is not None for result in retries),1)
        state = self.store.overview(self.admin)
        self.assertEqual((state["daily"]["used"],state["active"]["risk"]),(2,1))

    def test_duplicate_replay_save_uses_one_daily_unit(self):
        self.limits(daily_jobs=1)
        library = ReplayLibrary(self.engine,"demo")
        library.quota = self.store
        library.start()
        selected = library.load(Open(source="demo",symbol="RELIANCE",day="2025-02-14"))
        tape = library.resolve(selected["session"])
        plan = dict(model="manual",cursor=7,commands=[])
        first = library.save(tape,plan,dict(summary={}))
        self.assertEqual(library.save(tape,plan,dict(summary={})),first)
        with self.assertRaises(QuotaExceeded):
            library.save(tape,dict(plan,cursor=8),dict(summary={}))
        self.assertEqual(self.store.overview(self.admin)["daily"]["replay"],1)
        self.assertEqual(len(library.archive()),1)
