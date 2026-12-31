"""Temporary SQLite or isolated PostgreSQL integration tests for paper FIX clearing."""
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from tests.python import test_fix_api as fix
from edgedesk.settlement import clearing_store
from edgedesk.settlement.clearing_schema import books, journal
from edgedesk.trading import fix_api
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

URL = fix.BASE + "/clearing"


class ClearingAPITests(unittest.TestCase):
    def setUp(self):
        fix.FixApiTests.setUp(self)
        self.start = self.send(dict(action="logon"), "logon")
        self.send(fix.BUY, "buy")

    send = fix.FixApiTests.send
    post = fix.FixApiTests.post

    def read(self, epoch=None):
        response = self.c.get(URL, params={"epoch":epoch} if epoch else {})
        self.assertEqual(response.status_code, 200, response.text[:200])
        return response.json()

    def submit(self, state, key, preview=False, **data):
        headers = {"Idempotency-Key":key, "X-Edge-CSRF":state["csrf"]}
        payload = dict(epoch=state["epoch"], archived=state["archived"], expected=state["revision"])
        response = self.c.post(URL + ("/preview" if preview else ""), headers=headers, json=payload | data)
        return response

    def ok(self, state, key, **data):
        response = self.submit(state, key, **data)
        self.assertEqual(response.status_code, 200, response.text[:240])
        return response.json()

    def test_signed_preview_concurrency_and_immutable_retry(self):
        before = self.book.read()
        r = self.read()
        self.assertEqual(r["outstanding"], {"INFY":40, "INR":-400000})
        due = r["pending"][0]["due"]
        lock = dict(action="lock", due=due)
        preview = self.ok(r, "check", preview=True, **lock)
        self.assertTrue(preview["preview"])
        self.assertEqual(self.read(), r)
        locked = self.ok(r, "hold", **lock)
        self.assertEqual(locked["receipt"], preview["receipt"])
        self.assertEqual(self.submit(r, "stale", **lock).status_code, 409)
        self.assertEqual(self.submit(r, "hold", action="calendar", holidays=[]).status_code, 409)
        cmd = dict(action="deliver", day=due, batch=1, percent=50)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.ok(locked, "part", **cmd), range(4)))
        self.assertEqual(sum(not result["replayed"] for result in results), 1)
        part = self.read()
        self.assertEqual(part["settled"], {"INFY":20, "INR":-200000})
        self.assertEqual(len(part["ledger"]), 1)
        failed = self.ok(part, "stop", action="fail", batch=1, day=due, reason="Settlement outage")
        self.assertEqual(failed["balances"], part["balances"])
        complete = self.ok(failed, "retry", **dict(cmd, percent=100))
        self.assertEqual(complete["balances"], {"INFY":40, "INR":9600000})
        self.assertEqual(complete["batches"][0]["status"], "SETTLED")
        self.assertEqual(self.ok(locked, "part", **cmd)["receipt"], part["ledger"][0])
        self.assertEqual(self.read(), dict(complete, receipt=None))
        self.assertEqual(self.book.read()["account"]["journal"], before["account"]["journal"])
        self.assertEqual(self.c.get(fix.BASE).json(), self.state)

    def test_fix_retry_after_restart_and_compensating_settlement(self):
        self.send(dict(action="flow", symbol="INFY", qty=10, side="2"), "flow")
        self.send(dict(action="cancel", original="C00002"), "cancel")
        ref = self.state["drop_copy"]["events"][0]["execution"]
        self.send(dict(action="correct", execution=ref, qty=10, price=9995, reason="Price error"), "price")
        corrected = self.read()
        due = corrected["pending"][0]["due"]
        locked = self.ok(corrected, "lock", action="lock", due=due)
        done = self.ok(locked, "pay", action="deliver", day=due, batch=1, percent=100)
        self.assertEqual(done["settled"]["INR"], -499950)
        ref = self.state["drop_copy"]["events"][0]["execution"]
        self.send(dict(action="bust", execution=ref, reason="Venue reversal"), "undo")
        adjusted = self.read()
        self.assertEqual(adjusted["outstanding"], {"INR":99950, "INFY":-10})
        self.assertEqual(adjusted["batches"], done["batches"])
        self.assertEqual(adjusted["cursor"], 4)
        self.assertGreater(adjusted["pending"][0]["due"], due)
        self.client_stack.close()
        app = fix.create_app(store=self.book, run_dashboard=False, run_outbox_worker=False,
                             run_risk_worker=False, run_close_worker=False, run_experiment_worker=False)
        with fix.TestClient(app, base_url="http://127.0.0.1:8787") as restarted:
            self.c = restarted
            restored = self.read()
            self.assertEqual(dict(restored, csrf=adjusted["csrf"]), adjusted)
            self.state = self.c.get(fix.BASE).json()
            old = dict(self.start, csrf=restored["csrf"])
            self.assertTrue(self.post(fix.BUY, "buy", old).json()["replayed"])
            self.assertEqual(self.read(), restored)

    def test_reset_preserves_pending_delivery_and_scope(self):
        previous = self.read()
        lock = dict(action="lock", due=previous["pending"][0]["due"])
        self.send(dict(action="reset"), "reset")
        self.assertEqual(self.submit(previous, "stale", **lock).status_code, 409)
        fresh = self.read()
        self.assertFalse(fresh["executions"])
        self.assertEqual(fresh["archives"][0]["epoch"], previous["epoch"])
        old = self.read(previous["epoch"])
        self.assertTrue(old["archived"])
        self.ok(old, "lock", **lock)
        self.send(dict(action="logon"), "new")
        self.send(fix.BUY, "buy2")
        self.assertEqual(self.read()["revision"], 1)
        self.assertEqual(len(self.read(previous["epoch"])["batches"]), 1)
        for account, owner in [("demo", "another"), ("other", "personal")]:
            self.assertFalse(clearing_store.run(self.engine, account, owner)["archives"])
            with self.assertRaises(clearing_store.Conflict):
                clearing_store.run(self.engine, account, owner, previous["epoch"])

    def test_rollback_after_insert_and_tamper_detection(self):
        before = self.read()
        original = clearing_store.Stream.flush

        def interrupted(stream, db):
            original(stream, db)
            raise SQLAlchemyError("deliberate interruption")

        with patch.object(clearing_store.Stream, "flush", interrupted):
            flow = dict(action="flow", symbol="INFY", qty=10, side="2")
            self.assertEqual(self.post(flow, "flow").status_code, 503)
            lock = dict(action="lock", due=before["pending"][0]["due"])
            self.assertEqual(self.submit(before, "lock", **lock).status_code, 503)
        self.assertEqual(self.read(), before)
        self.assertEqual(self.c.get(fix.BASE).json(), self.state)
        self.send(flow, "flow")
        self.assertEqual(self.read()["cursor"], 2)
        with self.engine.begin() as db:
            db.execute(journal.update().where(journal.c.revision == 1).values(receipt={"bad":True}))
        self.assertEqual(self.c.get(URL).status_code, 503)
        self.assertEqual(self.submit(before, "lock", **lock).status_code, 503)

    def test_legacy_session_and_calendar(self):
        # Reproduce an existing 0023 FIX session at its first opening after migration.
        with self.engine.begin() as db:
            db.execute(journal.delete())
            db.execute(books.delete())
        legacy = self.read()
        due = legacy["pending"][0]["due"]
        with self.engine.connect() as db:
            self.assertIsNone(db.execute(select(books)).first())
        revised = self.ok(legacy, "closed", action="calendar", holidays=[due])
        self.assertGreater(revised["pending"][0]["due"], due)
        self.assertEqual(revised["cursor"], 1)
        self.assertEqual(self.read(), dict(revised, receipt=None))
        with self.engine.connect() as db:
            self.assertEqual(len(db.execute(select(journal)).all()), 2)

    def test_input_permissions_and_paper_only(self):
        r = self.read()
        for url in (URL, URL + "/preview"):
            self.assertEqual(self.c.post(url, json={}).status_code, 403)
            for role in fix.team_access.ALL:
                self.assertEqual(fix.team_access.permitted("POST", url, role), role in ("admin","trader"))
        self.assertEqual(self.submit(r, "raw", action="execution", qty=1).status_code, 422)
        self.assertEqual(self.submit(r, "bad", action="calendar", holidays=["2027-02-30"]).status_code, 422)
        self.assertEqual(self.submit(r, "bad", action="calendar", holidays=[], owner="x").status_code, 422)
        self.assertEqual(self.submit(r, "bad", action="deliver", day=r["today"], batch=1,
                                     percent=True).status_code, 422)
        from fastapi import FastAPI
        offline = FastAPI()
        offline.include_router(fix_api.router("token", enabled=False))
        with fix.TestClient(offline) as client:
            self.assertEqual(client.get(URL).status_code, 403)
