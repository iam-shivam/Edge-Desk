"""Fail-closed release decisions, deterministic simulated routing and dashboard boundaries."""
from contextlib import nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from deploy import canary, release
from edgedesk.operations.canary import read_report, timing, validate

A = dict(commit="a"*40, sha256="1"*64)
B = dict(commit="b"*40, sha256="2"*64)


def simulation(change=None, both=None, slot=None, trace=None):
    def worker(name):
        index = 0
        def send(request):
            nonlocal index
            if request["type"] == "audit":
                batches = index//20
                reply = dict(ok=True, revision=batches*18, postings=batches*20+1, fills=batches*8,
                             executions="2"*64, brokerage=10, fees=20, net_cash=-batches*600-20,
                             charge_lines="e"*64)
            else:
                index = request["index"]
                step = (index-1)%10+1
                if trace is not None:
                    trace.append((name, index, deepcopy(request)))
                reply = dict(ms=2, accepted=step!=8, replayed=step==3, revision=index-(index-1)//10-int(step>=3),
                             receipt="1"*64, order_id=index, ok=True, cash=10_000_000-index//10*300,
                             reserved=0, equity=10_000_000-index//10*300, realized=-index//10*300 if step==10 else 0,
                             unrealized=0, positions="2"*64, orders="3"*64, ledger="4"*64, summary="5"*64)
            if both:
                both(index, reply)
            if name == "candidate" and change:
                change(index, reply)
            return reply
        return send
    return canary.evaluate(A, B, lambda:nullcontext((worker("baseline"), worker("candidate"))), slot)


class CanaryTests(unittest.TestCase):
    def test_real_primary_sequence_and_mirrored_intents(self):
        trace = []
        data = simulation(trace=trace)
        self.assertEqual(data["decision"], "PROMOTE")
        self.assertFalse(data["applied"])
        self.assertEqual([s["primary"] for s in data["stages"]], [0,2,10,20])
        self.assertEqual(len(trace), 160)
        for left, right in zip(trace[::2],trace[1::2]):
            self.assertNotEqual(left[0], right[0])
            self.assertEqual(left[1:], right[1:])
        self.assertEqual([i for name,i,_ in trace[::2] if name=="candidate" and i<=40], [22,32])
        self.assertEqual(trace[2][2]["key"],trace[4][2]["key"])
        self.assertEqual(trace[12][2]["command"]["order_id"], 6)

    def test_one_paise_stops_traffic_at_the_first_difference(self):
        trace = []
        def drift(i, row):
            if i == 42:
                row["cash"] -= 1
        report = simulation(drift, trace=trace)
        self.assertEqual((report["decision"], report["traffic"]), ("ROLLBACK",0))
        self.assertEqual(report["difference"], dict(field="cash", baseline=9998800, candidate=9998799))
        self.assertEqual([s["status"] for s in report["stages"]], ["passed","passed","failed"])
        self.assertEqual(trace[-1][1],42)

    def test_charge_and_ledger_changes_block_promotion(self):
        for field in ("ledger", "charge_lines", "positions", "fees", "brokerage", "postings", "realized", "replayed"):
            def drift(i, row):
                if i>=21 and field in row:
                    old = row[field]
                    row[field] = "c"*64 if type(old) is str else not old if type(old) is bool else old+1
            with self.subTest(field=field):
                report = simulation(drift)
                self.assertEqual(report["difference"]["field"],field)
                self.assertEqual(report["decision"],"ROLLBACK")

    def test_both_wrong_cannot_approve(self):
        for key, value in (("cash",0), ("revision",0), ("replayed",False), ("accepted",True),
                           ("ok",False), ("postings",1), ("net_cash",0)):
            def wrong(i, row):
                if key in row:
                    row[key] = value
            with self.subTest(field=key):
                report = simulation(both=wrong)
                self.assertEqual((report["decision"], report["reason"],report["traffic"]), ("HOLD","baseline",0))

    def test_latency_thresholds_and_nearest_rank(self):
        self.assertEqual(timing(list(range(1,21))), {"p95":19,"p99":20})
        for metric in ("p95","p99"):
            def slow(i, row):
                if "ms" in row and (metric=="p95" or i==60):
                    row["ms"] = 1100
            report = simulation(slow)
            self.assertEqual(report["decision"], "ROLLBACK")
            self.assertEqual(report["difference"]["field"], metric)
        ok = simulation(lambda i,row:row.update(ms=250) if "ms" in row else None)
        self.assertEqual(ok["decision"], "PROMOTE")

    def test_worker_died_or_bad_telemetry_holds(self):
        for value in (None, -2, float("inf"), float("nan"), True):
            def broken(i, row):
                if value is None:
                    raise BrokenPipeError("private diagnostics")
                row["ms"] = value
            data = simulation(broken)
            self.assertEqual((data["decision"], data["reason"]), ("HOLD","unavailable"))
            self.assertNotIn("private",json.dumps(data))
        with self.assertRaises(canary.Unavailable):
            canary.exchange(None, Queue(), None, .001)

    def test_malformed_or_contradictory_evidence_is_rejected(self):
        good = simulation()
        for change in (lambda d:d.update(traffic=0),lambda d:d.update(applied=True),lambda d:d.update(candidate=A),
                       lambda d:d.update(hidden="data"),lambda d:d["stages"].pop(),
                       lambda d:d["stages"][0].update(primary=1),lambda d:d["stages"][1].update(checked=5),
                       lambda d:d["stages"][3]["audit"].update(cash=0),
                       lambda d:d["stages"][0]["candidate"].update(p99=10000),
                       lambda d:d.update(decision="ROLLBACK")):
            item = deepcopy(good)
            change(item)
            with self.assertRaises(ValueError):
                validate(item)

    def test_switch_only_on_pass_and_binds_to_approved_slot_and_digests(self):
        slot = "a"*32
        active = dict(A, slot=slot, isolated=True)
        slow = simulation(lambda i,r:r.update(ms=5000) if "ms" in r else None,slot=slot)
        passed = simulation(slot=slot)
        with TemporaryDirectory() as tmp, \
                patch.object(release,"state",return_value={"active":active}), \
                patch.object(release,"build",return_value=B), \
                patch.object(release,"read_bundle",side_effect=[(A,{},b""),(B,{},b"")]*3), \
                patch.object(canary,"evaluate") as evaluate, patch.object(release,"switch") as switch:
            root = Path(tmp)
            evaluate.return_value = slow
            result = canary.run(root,root=root,expected=slot)
            self.assertFalse(result["applied"])
            switch.assert_not_called()
            evaluate.return_value = deepcopy(passed)
            switch.side_effect = release.Refused("changed")
            result = canary.run(root,root=root,expected=slot)
            self.assertEqual((result["decision"],result["reason"]), ("HOLD","switch"))
            switch.assert_called_once_with(root,root/"candidate.zip",B["sha256"],commit=B["commit"],
                                           expected=slot,expected_sha=A["sha256"],isolated=True)
            switch.side_effect = None
            switch.return_value = {"active":{"slot":"f"*32}}
            evaluate.return_value = deepcopy(passed)
            result = canary.run(root,root=root,expected=slot)
            self.assertEqual((result["applied"],result["slot"]), (True,"f"*32))

    def test_missing_or_stale_baseline_and_same_commit_are_refused(self):
        with TemporaryDirectory() as tmp, patch.object(release,"switch") as switch:
            root = Path(tmp)
            for expected in (None,"empty","a"*32):
                with self.assertRaises(release.Refused):
                    canary.run(root,root=root,expected=expected)
            with patch.object(release,"build",return_value=B), \
                    patch.object(release,"read_bundle",return_value=(B,{},b"")), self.assertRaises(release.Refused):
                canary.run(root)
            switch.assert_not_called()

    def test_digest_guard_stops_a_replaced_baseline_under_the_writer_lock(self):
        with TemporaryDirectory() as tmp, patch.object(release,"read_bundle") as load:
            root = Path(tmp)
            active = dict(A, slot="e"*32, version="old")
            release.save(root/"status.json",dict(format=release.REPORT,active=active,previous=None,history=[]))
            with self.assertRaisesRegex(release.Refused, "Baseline package changed"):
                release.switch(root, root/"next.zip", B["sha256"], expected=active["slot"],
                               expected_sha="9"*64)
            load.assert_not_called()
            self.assertEqual(release.state(root)["active"],active)

    def test_ci_receipt_must_match_the_fresh_build(self):
        with TemporaryDirectory() as tmp, patch.object(release, "build", return_value=B), \
                patch.object(canary, "worker") as workers:
            root = Path(tmp)
            receipt = root/"receipt.json"
            release.save(receipt, A)
            with self.assertRaisesRegex(release.Refused, "Receipt differs"):
                canary.run(root,package=root/"bundle.zip",receipt=receipt)
            workers.assert_not_called()

    def test_host_cannot_be_changed_by_an_imported_report(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"canary.json"
            self.assertIsNone(read_report(path))
            path.write_bytes(b"x"*65537)
            with self.assertRaises(ValueError):
                read_report(path)
            data = simulation()
            path.write_text(json.dumps(data))
            self.assertEqual(read_report(path),data)


class CanaryDashboardTests(unittest.TestCase):
    def test_read_only_current_slot_only(self):
        try:
            from fastapi.testclient import TestClient
            from edgedesk.web.paper_api import create_app
            from edgedesk.trading.paper_store import PaperStore, database_engine
        except (ImportError,RuntimeError):
            if os.getenv("EDGE_REQUIRE_API"):
                raise
            self.skipTest("Requires Paper Desk test dependencies")
        root = Path(self.enterContext(TemporaryDirectory()))
        engine = database_engine(root/"paper.sqlite3")
        self.addCleanup(engine.dispose)
        app = create_app(store=PaperStore(engine), run_dashboard=False, run_outbox_worker=False,
                         run_close_worker=False, run_experiment_worker=False, run_risk_worker=False)
        app.state.deployment_file = root/"status.json"
        app.state.deployment_slot = "a"*32
        route = "/api/v1/ops/canary"
        with TestClient(app,base_url="http://127.0.0.1:8787") as client:
            self.assertEqual(client.get(route).json(), {"report":None,"stale":False})
            report = simulation(slot="a"*32)
            release.save(root/"canary.json",report)
            self.assertEqual(client.get(route).json()["report"],report)
            self.assertIn(client.post(route,json={}).status_code,(403,405))
            app.state.deployment_slot = "b"*32
            self.assertEqual(client.get(route).json(),{"report":None,"stale":True})
            release.save(root/"canary.json",dict(report,secret="no"))
            self.assertEqual(client.get(route).status_code,503)
