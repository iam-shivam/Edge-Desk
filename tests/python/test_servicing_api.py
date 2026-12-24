"""Browser-session controls and persistence for the paper asset-servicing APIs."""
from datetime import timedelta
import os
import secrets
import unittest
from uuid import uuid4

try:
    import argon2
    import jwt
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install optional paper API test dependencies") from exc

from edgedesk.settlement.entitlements import HEADER
from edgedesk.trading.paper_store import PaperStore
from edgedesk.web.paper_api import create_app
from tests.python.test_operations_api import database, STAMP, URL


ACTIONS = "/api/v1/corporate-actions"
NAV = "/api/v1/nav"
IMPORT = ACTIONS + "/import"
ANNOUNCEMENT = ",".join(HEADER) + "\nD1,INFY,DIVIDEND,2025-02-13,2025-02-17,2025-02-17,2025-02-21,5.00,,\n"


def valuation(view, **marks):
    keys = ("today", "revision", "version", "action_version", "snapshot_version")
    return dict({k:view[k] for k in keys}, marks=marks)


class ServicingApiTests(unittest.TestCase):
    def setUp(self):
        engine = database(self, os.getenv("EDGE_TEST_PG") == "1")
        self.book = PaperStore(engine, clock=lambda: STAMP)

    def app(self, team=False):
        return create_app(store=self.book, team=team, run_dashboard=False, run_close_worker=False,
                          run_risk_worker=False, run_experiment_worker=False, run_outbox_worker=False)

    def start(self, team=False):
        app = self.app(team)
        self.client = self.enterContext(TestClient(app, base_url=URL))
        if team:
            for path in (ACTIONS, NAV, NAV + "/snapshots/1"):
                self.get(path, 401)
            self.password = secrets.token_urlsafe(24)
            app.state.identity.bootstrap("owner", self.password)
            self.csrf = self.get("/api/v1/auth/session")["csrf"]
            self.login("owner")
        else:
            self.csrf = self.get(ACTIONS)["csrf"]

    def login(self, user):
        self.post("/api/v1/auth/login", dict(username=user, password=self.password))

    def get(self, path, status=200):
        response = self.client.get(path)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def post(self, path, body, status=200, key=None):
        headers = {"X-Edge-CSRF":self.csrf, "Idempotency-Key":key or uuid4().hex}
        response = self.client.post(path, json=body, headers=headers)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_action_import_amend_and_cancel_preserves_history(self):
        self.start()
        initial = self.book.read()
        initial_nav = self.get(NAV)
        first = self.post(IMPORT, dict(csv_text=ANNOUNCEMENT), key="register")
        self.post(NAV + "/snapshot", valuation(initial_nav), 409)
        action, = first["items"]
        self.assertEqual((action["reference"], action["amount"], action["status"]), ("D1", 500, "scheduled"))
        again = self.post(IMPORT, dict(csv_text=ANNOUNCEMENT), key="register")
        self.assertEqual(again["items"], first["items"])
        path = f"{ACTIONS}/{action['id']}"
        amendment = dict(csv_text=ANNOUNCEMENT.replace("5.00", "5.25"),
                         version=action["version"], note="Confirmed the revised notice")
        updated, = self.post(path + "/amend", amendment)["items"]
        self.assertEqual(updated["amount"], 525)
        self.assertEqual(updated["version"], action["version"] + 1)
        self.post(path + "/amend", amendment, 409)
        cancelled, = self.post(path + "/cancel", dict(version=updated["version"],
                                                      note="Issuer withdrew this notice"))["items"]
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(len(cancelled["history"]), 3)
        self.assertEqual(self.book.read(), initial)

    def test_multi_notice_request_over_default_body_limit_is_atomic(self):
        self.start()
        days = [(STAMP.date()+timedelta(days=i)).isoformat() for i in range(1, 81)]
        rows = [f"D{i},INFY,DIVIDEND,2025-02-13,{day},{day},{day},5.00,,\n"
                for i, day in enumerate(days)]
        text = ",".join(HEADER) + "\n" + "".join(rows)
        self.assertGreater(len(text), 4096)
        # A different reference cannot claim the same instrument, action and record date.
        self.post(IMPORT, dict(csv_text=text + rows[0].replace("D0,", "OTHER,")), 409)
        self.assertEqual(self.get(ACTIONS)["items"], [])
        imported = self.post(IMPORT, dict(csv_text=text))
        self.assertEqual(len(imported["items"]), len(rows))

    def test_valuation_preview_is_transient_and_snapshot_persists(self):
        with TestClient(self.app(), base_url=URL) as self.client:
            opening = self.get(NAV)
            self.csrf = opening["csrf"]
            self.post("/api/v1/paper/order", dict(symbol="INFY", side="BUY", qty=2, kind="MARKET"))
            before = self.book.read()
            self.post(NAV + "/snapshot", valuation(opening), 409)
            live = self.get(NAV)
            body = valuation(live, INFY=200_000)
            simulated = self.post(NAV + "/preview", body)
            self.assertEqual(simulated["report"]["positions"][0]["mark"], 200_000)
            self.assertEqual(simulated["report"]["market_value"], 400_000)
            self.assertEqual(self.get(NAV), live)
            saved = self.post(NAV + "/snapshot", body, key="day1")
            snapshot, = saved["history"]
            self.assertEqual(snapshot["nav"], simulated["report"]["nav"])
            repeated = self.post(NAV + "/snapshot", body, key="day1")
            self.assertEqual(repeated["history"], saved["history"])
            self.post(NAV + "/snapshot", dict(body, marks={"INFY":190_000}), 409, key="day1")
            self.assertEqual(self.book.read(), before)
        with TestClient(self.app(), base_url=URL) as self.client:
            self.assertEqual(self.get(NAV)["history"], saved["history"])
            detail = self.get(f"{NAV}/snapshots/{snapshot['id']}")
            self.assertEqual(detail["report"], simulated["report"])
            self.assertEqual(self.book.read(), before)

    def test_invalid_or_untrusted_requests_do_not_write(self):
        self.start()
        view = self.get(NAV)
        self.get(NAV + "/snapshots/1234", 404)
        for path in (IMPORT, ACTIONS + "/1/approve", NAV + "/preview", NAV + "/snapshot"):
            self.assertEqual(self.client.post(path, json={}).status_code, 403)
            response = self.client.post(path, json={}, headers={"X-Edge-CSRF":self.csrf})
            self.assertEqual(response.status_code, 422)
        private = ANNOUNCEMENT + "confidential,private,raw,data\n"
        invalid = self.post(IMPORT, dict(csv_text=private), 422)
        self.assertNotIn("confidential", str(invalid))
        self.post(IMPORT, dict(csv_text=ANNOUNCEMENT, account="other"), 422)
        for marks in (dict(INFY=True), dict(INFY=12.34), dict(INFY=-1), dict(UNKNOWN=5)):
            self.post(NAV + "/preview", valuation(view, **marks), 422)
        self.post(NAV + "/snapshot", dict(valuation(view), account="other"), 422)
        self.assertEqual(self.get(ACTIONS)["items"], [])
        self.assertEqual(self.get(NAV), view)

    def test_team_session_boundaries_and_no_bearer_access(self):
        self.start(team=True)
        key = self.post("/api/v1/keys", dict(label="Paper view", scopes=["paper"]), 201)["token"]
        for role in ("trader", "auditor", "analyst", "risk"):
            self.post("/api/v1/auth/users", dict(username=role+"1", role=role, password=self.password), 201)
        self.login("trader1")
        trader = self.get(ACTIONS)
        self.assertTrue(trader["team"] and trader["can_import"])
        self.assertFalse(trader["can_manage"])
        action, = self.post(IMPORT, dict(csv_text=ANNOUNCEMENT))["items"]
        self.assertEqual(action["maker"], "trader1")
        path = f"{ACTIONS}/{action['id']}"
        for change in ("approve", "cancel", "return", "process"):
            self.post(path + "/" + change, {}, 403)
        book = self.get(NAV)
        self.assertFalse(book["can_save"])
        self.post(NAV + "/preview", valuation(book))
        self.post(NAV + "/snapshot", valuation(book), 403)
        self.login("risk1")
        self.assertTrue(self.get(ACTIONS)["can_manage"])
        risk = self.get(NAV)
        self.assertTrue(risk["can_save"])
        row, = self.post(NAV + "/snapshot", valuation(risk))["history"]
        detail = f"{NAV}/snapshots/{row['id']}"
        self.login("auditor1")
        self.assertFalse(self.get(ACTIONS)["can_import"])
        self.post(IMPORT, dict(csv_text=ANNOUNCEMENT), 403)
        for change in ("amend", "freeze", "reconcile", "approve", "cancel", "return", "process"):
            self.post(path + "/" + change, {}, 403)
        audit = self.get(NAV)
        self.assertFalse(audit["can_save"])
        self.post(NAV + "/preview", valuation(audit))
        self.post(NAV + "/snapshot", valuation(audit), 403)
        self.assertEqual(self.get(detail)["actor"], "risk1")
        for route in (ACTIONS, NAV, detail):
            response = self.client.get(route, headers={"Authorization":"Bearer " + key})
            self.assertEqual(response.status_code, 403)
        self.login("analyst1")
        for route in (ACTIONS, NAV, detail):
            self.get(route, 403)
        self.post(NAV + "/preview", valuation(audit), 403)
