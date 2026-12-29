"""Failure injection, isolation, recovery, APIs and concurrent monitor workers."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
import unittest
from unittest.mock import patch

from tests.python import test_paper_api as fixture
from sqlalchemy import event
from edgedesk.trading import anomaly, impact_lab, surveillance
from edgedesk.trading.intelligence_store import Intelligence
from edgedesk.trading.paper_store import transaction

URL = fixture.API+"/surveillance"
POLICY = "surveillance/policy"


class MonitorTests(unittest.TestCase):
    post = fixture.PaperTests.post

    def setUp(self):
        fixture.PaperTests.setUp(self)
        self.service = self.client.app.state.intelligence
        self.monitor = self.service.monitor

    def reject(self, i):
        self.assertEqual(self.post("order", fixture.buy(qty=999999), f"reject{i}").status_code, 409)

    def wait_for(self, rev):
        for _ in range(200):
            if self.service.inbox()["through"] == rev:
                return
            time.sleep(.05)
        self.fail("Surveillance did not catch up")

    def test_approved_policy_older_than_recent_window(self):
        self.wait_for(0)
        self.service.close()
        policy = dict(anomaly.DEFAULTS, cutoff=72)
        with transaction(self.store.engine) as db:
            db.execute(self.monitor.policies.insert(), [
                dict(account=self.store.source, version=i, config=policy if i==2 else anomaly.DEFAULTS,
                     at=self.clock.isoformat(), maker="owner", note="Threshold review",
                     status="APPROVED" if i==2 else "REJECTED", effective=1 if i==2 else None)
                for i in range(2, 25)])
        with patch.object(self.monitor, "_policies", side_effect=AssertionError("Unbounded policy read")):
            report = self.monitor.report()
            self.assertEqual([r["version"] for r in report["history"]], list(range(24,4,-1)))
            self.assertEqual(report["active"]["version"], 2)
            self.assertEqual(self.service.inbox()["rules"], surveillance.rules_for(policy))

    def test_worker_independence_and_read_only_socket(self):
        entered, release = Event(), Event()
        def block(*args):
            entered.set()
            release.wait(25)
            return {"test": True}
        socket = "ws://127.0.0.1:8787/ws/v1/surveillance"
        self.wait_for(0)
        with patch.object(impact_lab, "simulate", block), self.client.websocket_connect(
                socket, headers={"origin":"http://127.0.0.1:8787"}) as ws:
            initial = ws.receive_json()
            try:
                body = dict(symbol="INFY", qty=2, side="BUY", price=999999, scenario="THIN", seed=7)
                self.assertEqual(self.post("liquidity",body).status_code,202)
                self.assertTrue(entered.wait(10))
                self.reject(1)
                self.wait_for(1)
                frame = ws.receive_json()
                if not frame["changed"]:
                    frame = ws.receive_json()
                self.assertNotEqual(initial["sequence"], frame["sequence"])
                self.assertEqual(set(frame), {"sequence","changed"})
                ws.send_json({"op":"place"})
                self.assertEqual(ws.receive()["type"], "websocket.close")
            finally:
                release.set()

    def test_tail_only_restart_and_full_verification(self):
        self.service.close()
        for i in range(1,10):
            self.reject(i)
        self.service.scan()
        before = self.service.inbox()["items"]
        self.assertIn("ANOMALY",{a["rule"] for a in before})
        self.reject(10)
        other = Intelligence(self.service.hub)
        other.start()
        self.addCleanup(other.close)
        self.wait_for(10)
        other.close()
        self.assertEqual(other.monitor.stats["batch"], 1)
        self.assertEqual(other.inbox()["items"], before)
        self.assertTrue(self.client.get(URL+"/audit").json()["ok"])
        self.assertEqual(self.client.get(URL+"/model").json()["settings"]["scored"], 2)
        self.assertTrue(self.store.reconcile()["ok"])

    def test_atomic_rollback_retry_and_duplicate_consumer(self):
        self.service.close()
        self.service.scan()
        for i in range(5):
            self.reject(i)
        def fail(conn, cursor, statement, params, context, many):
            if statement.lower().startswith("update edge_surveillance_checkpoints"):
                raise RuntimeError("simulated crash")
        event.listen(self.engine, "before_cursor_execute", fail)
        try:
            with self.assertRaises(RuntimeError):
                self.service.scan()
        finally:
            event.remove(self.engine, "before_cursor_execute", fail)
        self.assertEqual(self.service.inbox()["items"], [])
        self.assertEqual(self.service.inbox()["through"], 0)
        from edgedesk.trading.surveillance_engine import Monitor
        second = Monitor(self.service)
        second.start()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda m:m.scan(), [self.monitor,second]))
        self.assertEqual(len(self.service.inbox()["items"]), 1)
        self.assertTrue(self.monitor.audit()["ok"])

    def test_policy_history_and_idempotency(self):
        self.service.close()
        for i in range(2):
            self.reject(i)
        proposal = dict(op="propose", version=1, note="Tighter test limits",
                        config=dict(anomaly.DEFAULTS,rejections=3))
        self.assertEqual(self.post(POLICY, dict(proposal,config=dict(proposal["config"],cutoff=1))).status_code,422)
        self.assertEqual(self.post(POLICY,proposal,"p").json()["status"], "PENDING")
        self.assertTrue(self.post(POLICY,proposal,"p").json()["replayed"])
        self.assertEqual(self.post(POLICY,proposal,"p2").status_code, 409)
        decision = dict(op="approve", version=2, note="Reviewed test limits")
        self.assertEqual(self.post(POLICY,decision,"d").json()["status"],"APPROVED")
        self.assertEqual(self.post(POLICY,dict(decision,op="reject"),"d").status_code,409)
        self.reject(3)
        self.service.scan()
        case, = self.service.inbox()["items"]
        self.assertEqual(case["evidence"]["policy"], 2)
        self.assertEqual(self.monitor.report()["active"]["effective"], 3)
        self.assertTrue(self.monitor.audit()["ok"])

    def test_corrupt_checkpoint_blocks_advancement(self):
        self.service.close()
        self.service.scan()
        with transaction(self.engine) as db:
            db.execute(self.monitor.checkpoints.update().values(windows={"profile":{}}))
        self.reject(1)
        with self.assertRaises(ValueError):
            self.service.scan()
        self.assertEqual(self.service.inbox()["through"], 0)
        self.assertEqual(self.client.get(URL+"/audit").status_code,409)

    def test_normal_fills_across_checkpoints_and_one_time_replay(self):
        self.service.close()
        for i in range(12):
            cmd = fixture.buy(side="BUY" if i%2==0 else "SELL")
            self.assertEqual(self.post("order",cmd,"trade"+str(i)).status_code,200)
            self.service.scan()
        self.assertEqual(self.monitor.stats["batch"],1)
        report = self.monitor.audit()
        self.assertTrue(report["ok"],report)
        self.assertEqual(self.monitor.report()["settings"]["scored"],4)
        self.assertIn("ROUND_TRIP", {c["rule"] for c in self.service.inbox()["items"]})

    def test_policy_rejection_keeps_prior_config(self):
        proposal = dict(op="propose", version=1, note="Evaluate this cutoff",
                        config=dict(anomaly.DEFAULTS, cutoff=58))
        self.assertEqual(self.post(POLICY,proposal,"make").status_code,200)
        decision = dict(op="reject", version=2, note="Excessive false positives")
        self.assertEqual(self.post(POLICY,decision,"check").status_code,200)
        self.assertEqual(self.monitor.report()["active"]["config"],anomaly.DEFAULTS)
        self.assertEqual(self.post(POLICY,proposal,"again").json()["version"],3)
