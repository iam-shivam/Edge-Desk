"""Offline API, real transactions and fault injection. Optional PostgreSQL run."""
import gc
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

try:
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.schema import CreateSchema, DropSchema
    import httpx
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_TEST_PG") or os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for optional Paper Desk API tests") from exc

from edgedesk.web.paper_api import API, create_app, ingest
from edgedesk.trading.paper_store import PaperStore, database_engine, transaction
from edgedesk.market.research import IST


def buy(symbol="INFY", qty=1, **kwargs):
    return dict(symbol=symbol, side="BUY", kind="MARKET", qty=qty) | kwargs


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.clock = datetime(2026, 12, 23, 10, 1, tzinfo=IST)
        if os.getenv("EDGE_TEST_PG") == "1":
            admin = database_engine()
            self.assertEqual(admin.dialect.name, "postgresql")
            schema = "test_paper_" + uuid4().hex
            with admin.begin() as conn:
                conn.execute(CreateSchema(schema))
            def cleanup():
                with admin.begin() as conn:
                    conn.execute(DropSchema(schema, cascade=True))
                admin.dispose()
            self.addCleanup(cleanup)
            self.engine = create_engine(admin.url, connect_args={"options":"-csearch_path="+schema})
        else:
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            if os.name == "nt":
                # Collect SQLite cursor cycles after pool disposal and before
                # Windows tries to remove the database file.
                self.addCleanup(gc.collect)
            self.engine = database_engine(Path(temp.name) / "test.sqlite3")
        self.addCleanup(self.engine.dispose)
        self.store = PaperStore(self.engine, cash=1_500_000, clock=lambda:self.clock)
        self.client = self.enterContext(TestClient(create_app(store=self.store, run_dashboard=False),
                                              base_url="http://127.0.0.1:8787"))
        self.token = self.client.get(API).json()["csrf"]
        self.headers = {"X-Edge-CSRF": self.token, "Idempotency-Key":"unique"}

    def post(self, action, body, key="unique"):
        return self.client.post(API+"/"+action, json=body,
                                headers={**self.headers, "Idempotency-Key":key})

    def test_dashboard_and_guards(self):
        self.assertIn("data-paper-desk", self.client.get("/").text)
        self.assertEqual(self.client.get("/trading.css").status_code, 200)
        self.assertEqual(self.client.get("/trading.js").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/health").json()["mode"], "paper")
        for url in ("/order", "/api/v1/live/order", "/local/config.xml", "/requirements.txt"):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(API,headers={"host":"other.example"}).status_code,403)
        self.assertEqual(self.client.post(API+"/order",json=buy()).status_code,403)
        for header in ({"Origin":"https://evil.example"}, {"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.client.post(API+"/order",json=buy(),
                             headers=self.headers|header).status_code,403)
        for payload in (buy(qty=True),buy(qty=0),buy(qty=1.5),buy(symbol="OTHER"),
                        buy(mode="live"),buy(kind="LIMIT",price=0)):
            self.assertEqual(self.post("order",payload).status_code,422)
        self.assertEqual(self.store.read()["revision"],0)

    def test_concurrent_reservations_and_restart(self):
        # Both stocks need INR 10,000 from a single INR 15,000 balance.
        barrier = Barrier(2)
        def attempt(sym):
            barrier.wait(timeout=10)
            return self.post("order",buy(sym,10,kind="LIMIT",price=100_000),sym)
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(attempt, ("RELIANCE","INFY")))
        self.assertEqual(sorted(r.status_code for r in responses), [200,409])
        winner = ("RELIANCE","INFY")[responses[1].status_code == 200]
        cmd = dict(action="order", **buy(winner,10,kind="LIMIT",price=100_000))
        for _ in range(100):
            self.assertTrue(self.store.submit("intent:"+winner, cmd)["replayed"])
        restart = PaperStore(self.engine, clock=lambda:self.clock)
        restart.start()
        data=restart.read()
        self.assertEqual(data["revision"],2)
        self.assertEqual(data["account"]["summary"]["available"],500_000)
        self.assertEqual(data["account"]["summary"]["reserved"],1_000_000)
        self.assertEqual(len(data["account"]["orders"]),1)
        self.assertTrue(restart.reconcile()["ok"])
        self.assertEqual(self.post("order",buy(winner,1),winner).status_code,409)

    def test_same_intent_race(self):
        def attempt(_):
            return self.store.submit("same",dict(action="order",**buy()))
        with ThreadPoolExecutor(5) as pool:
            responses=list(pool.map(attempt,range(10)))
        self.assertEqual(sum(not r["replayed"] for r in responses),1)
        self.assertEqual(self.store.read()["account"]["positions"][0]["qty"],1)

    def test_fill_cancel_halt_and_limits(self):
        r=self.post("order",buy("INFY",4,kind="LIMIT",price=10000),"order")
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["account"]["summary"]["reserved"],40000)
        r=self.post("tick",dict(symbol="INFY",price=9999,volume=2),"quote")
        self.assertEqual(r.json()["account"]["orders"][0]["status"],"PARTIAL")
        self.assertEqual(self.post("cancel",dict(order_id=1),"cancel").status_code,200)
        limits=dict(max_order=10000,max_symbol=20000,max_gross=30000,daily_loss=100)
        self.assertEqual(self.post("limits",limits,"limit").status_code,200)
        self.assertEqual(self.post("order",buy(qty=3),"bad").status_code,409)
        self.assertEqual(self.post("halt",{"enabled":True},"stop").status_code,200)
        self.assertEqual(self.post("order",buy(),"stopped").status_code,409)
        self.assertTrue(self.client.get(API+"/reconcile").json()["ok"])
        self.assertEqual(self.store.read()["account"]["summary"]["reserved"],0)

    def test_scanner_separation_and_freshness(self):
        store=PaperStore(self.engine,"public",clock=lambda:self.clock)
        with TestClient(create_app("public",store,False),base_url="http://localhost:8787") as other:
            token=other.get(API).json()["csrf"]
            response=other.post(API+"/tick",json=dict(symbol="INFY",price=100,volume=3),
                                headers={**self.headers,"X-Edge-CSRF":token})
            self.assertEqual(response.status_code,403)
        tick=dict(stamp=self.clock.replace(minute=0).isoformat(),price=120.07,
                  series=[["09:55",0,0,0,120.07,10]])
        for _ in range(2):
            ingest(store, {"INFY":tick}, {})
        self.assertEqual(store.read()["revision"],1)
        self.assertTrue(store.submit("one",dict(action="order",**buy()))["accepted"])
        self.clock+=timedelta(minutes=6)
        self.assertFalse(store.submit("two",dict(action="order",**buy()))["accepted"])
        self.assertFalse(store.read()["account"]["quotes"]["INFY"]["fresh"])
        self.assertTrue(store.reconcile()["ok"])
        self.assertEqual(self.store.read()["revision"],0)

    def test_rollback_and_reconciliation(self):
        original=self.store._record
        def fail(*args,**kwargs):
            original(*args,**kwargs)
            raise RuntimeError("Simulated power failure before commit")
        with patch.object(self.store,"_record",fail),self.assertRaises(RuntimeError):
            self.store.submit("txn",dict(action="order",**buy()))
        self.assertEqual(self.store.read()["revision"],0)
        self.assertTrue(self.store.submit("txn",dict(action="order",**buy()))["accepted"])
        self.assertTrue(self.store.reconcile()["ok"])
        with transaction(self.engine) as db:
            t=self.store.postings
            db.execute(t.update().where(t.c.id==1).values(amount=t.c.amount+100))
        self.assertFalse(self.store.reconcile()["ok"])
