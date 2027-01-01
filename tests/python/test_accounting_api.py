"""Check the entire paper history API on a fresh SQLite file or isolated PostgreSQL schema."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

from tests.python import test_lifecycle_api as base
from edgedesk.settlement import accounting_api, accounting_store as store, accounting_journal
from edgedesk.settlement.accounting_schema import closes, cuts
from edgedesk.settlement.lifecycle_schema import events, heads
from edgedesk.trading.paper_store import Conflict
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError

URL = accounting_api.BASE


class FinancialTests(unittest.TestCase):
    setUp = base.LifecycleTests.setUp
    post = base.LifecycleTests.post
    send = base.LifecycleTests.send
    clear = base.LifecycleTests.clear
    first_batch = base.LifecycleTests.first_batch

    def report(self, **kwargs):
        response = self.c.get(URL, params=kwargs)
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def freeze(self, r, key="seal", **patches):
        request = dict(epoch=r["epoch"], expected=r["tail"], day=r["day"])
        return self.c.post(URL, json={**request, **patches}, headers={
            "X-Edge-CSRF":r["csrf"], "Idempotency-Key":key})

    def settled(self):
        batch = self.first_batch()
        self.clear("paid",action="deliver",percent=100,**batch)
        self.send(dict(action="cancel",original="C00002"),"cancel")
        self.worker.scan()
        return self.report(day=batch["day"])

    def test_close_correct_restate_bust_and_replay_without_mutating_settlement(self):
        first = self.settled()
        self.assertEqual(first["status"],"OK",first["checks"])
        self.assertTrue(all(first["checks"].values()))
        self.assertEqual(first["original"]["settled"]["INFY"],40)
        frozen = self.freeze(first)
        self.assertEqual(frozen.status_code,200,frozen.text[:240])
        self.assertEqual(self.freeze(first,"again").status_code,409)
        proof = frozen.json()["closes"][0]["proof"]
        old = self.c.get(base.CLEAR).json()["ledger"]
        execution = self.state["drop_copy"]["events"][0]["execution"]
        self.send(dict(action="correct",execution=execution,qty=40,price=9995,reason="Price error"),"amend")
        self.worker.scan()
        result = self.report(day=first["day"])
        self.assertEqual(result["original"],first["revised"])
        self.assertEqual(result["revised"]["totals"]["cost"],399800)
        self.assertEqual(result["revised"]["outstanding"],{"INR":200})
        self.assertEqual(result["delta"]["cash"],200)
        self.assertEqual(result["delta"]["settled_cash"],0)
        self.assertEqual(result["changes"][-1]["root"],execution)
        self.assertEqual(result["closes"][0]["proof"],proof)
        self.assertTrue(self.freeze(first).json()["replayed"])
        corrected = self.state["drop_copy"]["events"][0]["execution"]
        self.send(dict(action="bust",execution=corrected,reason="Venue reversal"),"reverse")
        self.worker.scan()
        after = self.report(day=first["day"])
        self.assertFalse(after["revised"]["positions"])
        self.assertEqual(after["original"],first["revised"])
        self.assertEqual(after["revised"]["outstanding"],dict(INR=400000,INFY=-40))
        self.assertEqual(self.c.get(base.CLEAR).json()["ledger"],old)
        self.assertEqual(after["closes"][0]["proof"],proof)

    def test_two_clocks_atomic_boundary_and_partial_delivery(self):
        self.assertEqual(self.report()["status"],"EMPTY")
        batch = self.first_batch()
        self.clear("part",action="deliver",percent=50,**batch)
        self.worker.scan()
        r = self.report()
        self.assertEqual([cut["seq"] for cut in r["cuts"]],[2,3,4])
        self.assertEqual(self.c.get(URL,params={"through":1}).status_code,409)
        stamp = datetime.fromisoformat(r["cuts"][0]["recorded"])
        before = self.report(known_at=(stamp-timedelta(microseconds=1)).isoformat())
        self.assertEqual(before["original"]["positions"],{})
        self.assertEqual(before["through"],0)
        at = self.report(known_at=stamp.isoformat())
        self.assertEqual(at["through"],2)
        self.assertEqual(at["original"]["totals"]["reserved"],150000)
        self.assertFalse(at["original"]["settled"])
        self.assertEqual(at["revised"]["settled"],dict(INFY=20,INR=-200000))
        self.assertEqual(at["delta"]["market"],0)
        self.assertEqual(at["delta"]["settled_cash"],-200000)
        prior_day = (datetime.fromisoformat(batch["day"])-timedelta(days=1)).date().isoformat()
        prior = self.report(day=prior_day,through=r["tail"])
        self.assertFalse(prior["revised"]["settled"])
        self.assertEqual(prior["revised"]["totals"]["market"],400000)
        self.send(dict(action="mark",symbol="INFY",price=9500),"mark")
        self.worker.scan()
        self.assertEqual(self.report(through=4)["delta"]["market"],-20000)

    def test_corrupt_checkpoint_and_immutable_close_block_publication_and_raise_alert(self):
        r = self.settled()
        self.assertEqual(self.freeze(r).status_code,200)
        with self.engine.begin() as db:
            db.execute(heads.update().values(proof="bad"))
        blocked = self.report()
        self.assertEqual(blocked["status"],"BLOCKED")
        self.assertIs(blocked["checks"]["checkpoint"],False)
        self.assertNotIn("revised",blocked)
        self.worker.monitor.check(dict(account="demo",owner="personal",epoch=self.epoch))
        self.assertEqual(self.report()["history"][0]["failed"],["checkpoint"])
        state = self.c.get(base.URL).json()
        base.LifecycleTests.control(self,state,"rebuild","fix")
        self.worker.scan()
        self.assertEqual(self.report()["history"][0]["status"],"OK")
        with self.engine.begin() as db:
            db.execute(closes.update().values(report={"changed":True}))
        damaged = self.report()
        self.assertEqual(damaged["status"],"BLOCKED")
        self.assertFalse(damaged["checks"]["closes"])
        self.assertEqual(self.freeze(r,"overwrite").status_code,409)
        self.assertIn("edge_finance_scans_total",self.c.get("/api/v1/ops/metrics").text)

    post_control = base.LifecycleTests.post_control

    def test_removed_close_cannot_be_silently_replaced(self):
        r = self.settled()
        self.assertEqual(self.freeze(r).status_code,200)
        with self.engine.begin() as db:
            db.execute(closes.delete())
        self.assertIs(self.report()["checks"]["closes"],False)
        self.assertEqual(self.freeze(r,"replacement").status_code,409)
        self.worker.monitor.check(dict(account="demo",owner="personal",epoch=self.epoch))
        self.assertEqual(self.report()["history"][0]["failed"],["closes"])

    def test_automatic_day_close_and_consumer_restarts(self):
        self.send(base.fix.BUY,"buy")
        self.worker.scan()
        today = self.report()
        stamp = datetime.fromisoformat(today["cuts"][0]["recorded"])
        future = stamp+timedelta(days=2)
        with patch.object(accounting_journal,"clock",return_value=future):
            # First wake-up after midnight is after a correction has already arrived.
            execution = self.state["drop_copy"]["events"][0]["execution"]
            self.send(dict(action="correct",execution=execution,qty=40,price=9995,reason="Price error"),"late")
            self.worker.scan()
            for _ in range(2):
                store.Monitor(self.engine,"demo",clock=lambda:future.timestamp()+_ * 120).poll()
        saved = self.report()
        self.assertEqual(len(saved["closes"]),1)
        self.assertTrue(saved["closes"][0]["automatic"])
        self.assertEqual(saved["closes"][0]["through"],2)
        self.assertEqual(saved["original"]["totals"]["cost"],400000)
        self.assertEqual(saved["revised"]["totals"]["cost"],399800)
        self.assertEqual(saved["status"],"OK")

    def test_atomic_abort_pending_and_concurrent_close(self):
        with patch.object(accounting_journal,"record",side_effect=SQLAlchemyError("aborted")):
            self.assertEqual(self.post(base.fix.BUY,"fail").status_code,503)
        self.assertEqual(self.report()["tail"],0)
        self.send(base.fix.BUY,"buy")
        pending = self.report()
        self.assertEqual(pending["status"],"PENDING")
        self.assertEqual(self.freeze(pending).status_code,409)
        self.worker.scan()
        r = self.report()
        def store_once(i):
            return self.freeze(r,"save"+str(i)).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(store_once,[1,2])),[200,409])
        with self.engine.connect() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(closes)),1)
        self.assertEqual(self.c.get(base.CLEAR).json()["revision"],1)

    def test_archive_permissions_interlock_and_rejected_parameters(self):
        r = self.settled()
        for params in ({"known_at":"2026-01-01T00:00:00"},{"day":"2026-02-30"},{"through":-1},
                       {"through":0,"known_at":"2026-12-15T00:00:00Z"}):
            self.assertEqual(self.c.get(URL,params=params).status_code,422)
        self.assertEqual(self.c.post(URL,json={}).status_code,403)
        self.assertEqual(self.freeze(r,owner="other").status_code,422)
        self.assertEqual(self.freeze(r,expected=1).status_code,409)
        with patch.object(store.interlock,"require_open",side_effect=Conflict("recovery")):
            self.assertEqual(self.freeze(r).status_code,409)
        self.send(dict(action="reset"),"restart")
        self.assertEqual(self.report()["status"],"EMPTY")
        archived = self.report(epoch=r["epoch"])
        self.assertTrue(archived["archived"])
        self.assertIsNone(archived["checks"]["ledger"])
        self.assertEqual(archived["revised"],r["revised"])
        with self.assertRaises(Conflict):
            store.run(self.engine,"demo","someone-else",r["epoch"])
        with self.assertRaises(Conflict):
            store.run(self.engine,"public","personal",r["epoch"])
        for role in base.fix.team_access.ALL:
            for method in ("GET","POST"):
                self.assertEqual(base.fix.team_access.permitted(method,URL,role),role in ("admin","trader"))

    def test_damaged_cut_and_event_fail_closed(self):
        original = self.settled()
        with self.engine.begin() as db:
            db.execute(cuts.update().where(cuts.c.seq==2).values(digest="wrong"))
        self.assertFalse(self.report()["checks"]["boundaries"])
        with self.engine.begin() as db:
            db.execute(events.update().where(events.c.seq==2).values(envelope={}))
        self.assertFalse(self.report()["checks"]["events"])
        self.assertEqual(self.freeze(original).status_code,409)
