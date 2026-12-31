"""Offline API, real transactions and fault injection. Optional PostgreSQL run."""
import gc
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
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
        # Restart scenarios can shut down the first app and its workers while
        # retaining the disposable database until the end of the test.
        self.client_stack = self.enterContext(ExitStack())
        self.client = self.client_stack.enter_context(TestClient(create_app(store=self.store, run_dashboard=False),
                                                      base_url="http://127.0.0.1:8787"))
        self.token = self.client.get(API).json()["csrf"]
        self.headers = {"X-Edge-CSRF": self.token, "Idempotency-Key":"unique"}

    def post(self, action, body, key="unique"):
        return self.client.post(API+"/"+action, json=body,
                                headers={**self.headers, "Idempotency-Key":key})

    def depth(self):
        return self.client.get(API + "/depth?symbol=INFY").json()["frame"]

    def test_exchange_multi_price_settlement_and_duplicate_request(self):
        self.client.app.state.exchange.close()  # step manually for deterministic prices
        frame = self.depth()
        self.assertEqual(len(frame["asks"]), 10)
        first, second = frame["asks"][:2]
        qty = first["qty"] + 1
        ticket = buy(qty=qty, tif="IOC")
        posted = self.post("exchange", ticket)
        self.assertEqual(posted.status_code, 200, posted.text)
        trades = posted.json()["receipt"]["trades"]
        self.assertEqual(len(trades), 3)
        debit = first["qty"]*first["price"] + second["price"]
        held = self.store.read()["account"]
        self.assertEqual(held["summary"]["cash"], 1_500_000 - debit)
        self.assertEqual(held["summary"]["reserved"], 0)
        self.assertEqual(self.depth()["asks"][0]["price"], second["price"])
        self.assertTrue(self.post("exchange", ticket).json()["replayed"])
        self.assertEqual(self.post("exchange", ticket | {"qty":1}).status_code, 409)
        self.assertEqual(self.store.read()["revision"], 1)
        sale = self.post("exchange", ticket | {"side":"SELL"}, "sell")
        self.assertEqual(sale.status_code, 200, sale.text)
        report = self.client.app.state.posttrade.read(self.store)
        fills = report["fills"]
        self.assertEqual(len(fills), len(trades) + len(sale.json()["receipt"]["trades"]))
        self.assertEqual(len({f["id"] for f in fills}), len(fills))
        self.assertEqual(sum(f["amount"] for f in fills if f["side"]=="BUY"), debit)
        self.assertEqual(sum(f["realized"] for f in fills),
                         self.store.read()["account"]["summary"]["realized"])
        self.assertTrue(self.store.reconcile()["ok"])

    def test_exchange_replacement_cancel_and_legacy_tick_isolation(self):
        self.client.app.state.exchange.close()
        ticket = buy(qty=2, kind="LIMIT", price=130_000, tif="GTC")
        self.assertEqual(self.post("exchange", ticket).status_code, 200)
        self.assertEqual(self.post("tick", dict(symbol="INFY", volume=8, price=129_999),
                                   "mark").status_code, 200)
        self.assertEqual(self.depth()["active"][0]["filled"], 0)
        change = dict(ticket, replace_id=1, expected_filled=0)
        for key, update in [("over", dict(qty=1000)), ("stale", dict(expected_filled=1))]:
            self.assertEqual(self.post("exchange", change | update, key).status_code, 409)
            self.assertEqual(self.depth()["reserved"], 260_000)
        new = self.post("exchange", change | dict(price=120_000, qty=1), "new").json()
        self.assertEqual(new["frame"]["active"][0]["replaces"], 1)
        self.assertEqual(self.post("cancel", dict(order_id=2), "cancel").status_code, 200)
        self.assertEqual(self.depth()["reserved"], 0)
        self.assertFalse(self.depth()["active"])
        self.assertTrue(self.store.reconcile()["ok"])

    def test_exchange_rested_fill_restart_and_halt(self):
        from edgedesk.trading.exchange import Exchange
        ex = self.client.app.state.exchange
        ex.close()
        price = self.depth()["anchor"]
        ticket = buy(qty=4, kind="LIMIT", price=price, tif="GTC")
        self.assertEqual(self.post("exchange", ticket).status_code, 200)
        self.assertEqual(self.depth()["bids"][0]["own"], 4)
        self.assertEqual(self.post("exchange", ticket | {"side":"SELL"}, "self").status_code, 409)
        other = Exchange(self.store)
        self.assertEqual(other.snapshot("INFY")["bids"], self.depth()["bids"])
        other.advance()
        other.advance()
        self.assertEqual(other.frames["INFY"]["active"][0]["filled"], 3)
        self.assertEqual(other.frames["INFY"]["reserved"], price)
        self.post("halt", {"enabled":True}, "halt")
        self.assertEqual(other.snapshot("INFY")["reserved"], 0)
        self.assertFalse(other.frames["INFY"]["active"])
        self.assertEqual(self.post("exchange", ticket, "halted").status_code, 409)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_exchange_guardrails_and_atomic_failures(self):
        ex = self.client.app.state.exchange
        ex.close()
        original = self.depth()
        ticket = buy(qty=5, tif="IOC")
        self.assertEqual(self.client.get(API+"/depth?symbol=BAD").status_code, 422)
        self.assertEqual(self.client.post(API+"/exchange", json=ticket).status_code, 403)
        for patch_data in ({"market":{}}, {"flow":True}, {"qty":True}, {"price":1.0},
                           {"symbol":"BAD"}, {"replace_id":1}, {"kind":"STOP"}):
            self.assertEqual(self.post("exchange", ticket | patch_data).status_code, 422)
        with patch.object(self.store, "_record", side_effect=RuntimeError("rollback")):
            with self.assertRaises(RuntimeError):
                ex.submit("x", ticket)
        self.assertEqual(self.store.read()["revision"], 0)
        self.assertEqual(original, self.depth())
        fail = ticket | dict(kind="LIMIT", price=original["asks"][0]["price"], tif="FOK")
        self.assertEqual(self.post("exchange", fail).status_code, 409)
        self.assertEqual(self.depth()["asks"], original["asks"])
        self.assertEqual(self.depth()["reserved"], 0)
        ioc = self.post("exchange", fail | {"tif":"IOC"}, "ioc").json()["frame"]
        self.assertEqual(ioc["recent"][0]["filled"], original["asks"][0]["qty"])
        self.assertEqual(ioc["recent"][0]["status"], "CANCELLED")
        self.assertEqual(ioc["reserved"], 0)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_exchange_concurrent_retry_and_gap_recovery(self):
        from edgedesk.trading.exchange import delta
        ex = self.client.app.state.exchange
        ex.close()
        initial = self.depth()
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: ex.submit("dup", buy(tif="IOC")), range(2)))
        self.assertEqual(sorted(r["replayed"] for r in replies), [False, True])
        self.assertEqual(self.store.read()["revision"], 1)
        latest = self.depth()
        self.assertEqual(len(latest["tape"]), 1)
        self.assertEqual(latest["shares"], 1)
        self.assertEqual(delta(initial, latest)["type"], "snapshot")
        ex.watch("INFY", 1)
        ex.advance()
        update = delta(latest, self.depth())
        self.assertEqual(update["type"], "delta")
        self.assertEqual(update["previous"], latest["sequence"])
        self.assertEqual(self.store.read()["revision"], 1)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_depth_socket_read_only_reconnect_and_no_tick_writes(self):
        from starlette.websockets import WebSocketDisconnect
        url = "ws://127.0.0.1:8787/ws/v1/depth?symbol=INFY"
        headers = {"origin":"http://127.0.0.1:8787"}
        for invalid in ({}, {"origin":"https://other.example"}, headers | {"authorization":"Bearer x"}):
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(url, headers=invalid):
                    pass
        with self.client.websocket_connect(url, headers=headers) as ws:
            first = ws.receive_json()
            self.assertEqual(first["type"], "snapshot")
            second = ws.receive_json()
            self.assertEqual(second["type"], "delta")
            self.assertEqual(second["previous"], first["sequence"])
            self.assertEqual(second["session"], first["session"])
            ws.send_json(buy())
            with self.assertRaises(WebSocketDisconnect):
                while True:
                    ws.receive_json()
        with self.client.websocket_connect(url, headers=headers) as ws:
            reset = ws.receive_json()
            self.assertEqual(reset["type"], "snapshot")
            self.assertGreaterEqual(reset["sequence"], second["sequence"])
        self.assertEqual(self.store.read()["revision"], 0)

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
            self.assertEqual(other.get(API+"/depth?symbol=INFY").status_code,403)
            self.assertEqual(other.get(API+"/algorithms?symbol=INFY").status_code,403)
            self.assertEqual(other.get(API+"/routing?symbol=INFY").status_code,403)
            self.assertEqual(other.post(API+"/exchange", json=buy(tif="IOC"),
                                       headers={**self.headers,"X-Edge-CSRF":token}).status_code,403)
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
