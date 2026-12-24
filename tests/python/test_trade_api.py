"""Exercise the complete tradebook HTTP boundary using isolated paper accounts."""
import os
import secrets
from time import monotonic, sleep
import unittest
from uuid import uuid4

try:
    import argon2
    import jwt
    from fastapi.testclient import TestClient
    from edgedesk.web.paper_api import create_app
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install optional API test dependencies") from exc

from edgedesk.settlement.trade_api import BASE
from edgedesk.settlement.trade_match import HEADER
from edgedesk.trading.paper_store import PaperStore
from tests.python.test_operations_api import database, STAMP, URL


def payload(view, **changes):
    fields = ("revision", "version", "trade_date", "settings", "settings_version")
    body = {k: view[k] for k in fields}
    return dict(body, csv_text=view["csv_template"]) | changes


class TradeApiTests(unittest.TestCase):
    def start(self, team=False):
        self.book = PaperStore(database(self, os.getenv("EDGE_TEST_PG") == "1"), clock=lambda: STAMP)
        app = create_app(store=self.book, team=team, run_dashboard=False, run_close_worker=False,
                         run_risk_worker=False, run_experiment_worker=False, run_outbox_worker=False)
        self.client = self.enterContext(TestClient(app, base_url=URL))
        if team:
            self.get(BASE, 401)
            self.get(BASE + "/batches/1", 401)
            self.password = secrets.token_urlsafe(24)
            app.state.identity.bootstrap("owner", self.password)
            self.csrf = self.get("/api/v1/auth/session")["csrf"]
            self.login("owner")
        else:
            self.csrf = self.get()["csrf"]

    def login(self, username):
        self.post("/api/v1/auth/login", dict(username=username, password=self.password))

    def get(self, path=BASE, status=200):
        response = self.client.get(path)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def post(self, path, body, status=200, key=None):
        headers = {"X-Edge-CSRF": self.csrf, "Idempotency-Key": key or uuid4().hex}
        response = self.client.post(path, json=body, headers=headers)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def buy(self):
        self.post("/api/v1/paper/order", dict(symbol="INFY", kind="MARKET", side="BUY", qty=2))

    def test_personal_preview_rate_versions_and_immutable_import(self):
        self.start()
        empty = self.get()
        self.assertFalse(empty["team"])
        self.assertTrue(empty["can_import"] and empty["can_configure"])
        self.assertEqual(empty["csv_template"].strip(), ",".join(HEADER))
        self.buy()
        self.post(BASE + "/import", payload(empty), 409)
        account = self.book.read()
        view = self.get(BASE + "?trade_date=2025-02-14")
        self.assertIn(",INFY,BUY,2,", view["csv_template"])
        self.assertEqual(view["settings"], view["presets"]["delivery"])
        self.assertEqual(view["labels"].keys(), view["settings"].keys())
        self.assertFalse(self.get(BASE + "?trade_date=2025-02-13")["charges"]["lines"])
        initial = self.post(BASE + "/preview", payload(view))
        self.assertIsNone(initial["id"])
        self.assertEqual(initial["summary"]["matched"], 1)
        self.assertEqual(initial["charges"], view["charges"])
        change = dict(settings=view["presets"]["intraday"], settings_version=view["settings_version"])
        simulation = self.post(BASE + "/preview", payload(view, **change))
        self.assertGreater(simulation["charges"]["totals"]["brokerage"], 0)
        self.assertEqual(simulation["lines"][0]["issues"], ["charges"])
        self.post(BASE + "/import", payload(view, **change), 409)
        self.assertEqual(self.get(), view)

        updated = self.post(BASE + "/settings", change, key="save")
        self.assertEqual(updated["settings_version"], view["settings_version"] + 1)
        self.assertEqual(updated["charges"], simulation["charges"])
        self.assertTrue(self.post(BASE + "/settings", change, key="save")["replayed"])
        self.post(BASE + "/settings", change, 409)
        for operation in ("/preview", "/import"):
            self.post(BASE + operation, payload(view), 409)

        # Import a statement with an incorrect quantity. This records a
        # personal discrepancy without creating a team case or posting cash.
        mismatch = updated["csv_template"].replace(",BUY,2,", ",BUY,3,")
        body = payload(updated, csv_text=mismatch)
        result = self.post(BASE + "/import", body, key="one")
        self.assertIsNone(result["case_id"])
        self.assertEqual(result["summary"]["exceptions"], 1)
        self.assertEqual(result["lines"][0]["issues"], ["qty"])
        self.assertFalse(result["replayed"])
        for key in ("one", "two"):
            repeat = self.post(BASE + "/import", dict(body, csv_text=mismatch.lower()), key=key)
            self.assertEqual(repeat["id"], result["id"])
            self.assertTrue(repeat["replayed"])
        self.post(BASE + "/import", payload(updated), 409, key="one")
        self.post(BASE + "/settings", dict(settings=view["settings"],
                                          settings_version=updated["settings_version"]))
        history = self.get()["history"]
        self.assertEqual([row["id"] for row in history], [result["id"]])
        self.assertNotIn("csv_text", history[0])
        self.assertEqual(self.get(f"{BASE}/batches/{result['id']}"), result)
        self.assertEqual(self.book.read(), account)

    def test_reject_invalid_requests_and_avoid_echoing_statement_data(self):
        self.start()
        view = self.get()
        self.get(BASE + "?trade_date=2025-02-30", 422)
        self.get(BASE + "?trade_date=2025-02-15", 422)
        self.get(BASE + "/batches/1", 404)
        for operation in ("/settings", "/preview", "/import"):
            self.assertEqual(self.client.post(BASE + operation, json={}).status_code, 403)
        path = BASE + "/import"
        headers = {"X-Edge-CSRF": self.csrf, "Content-Type": "application/json"}
        self.assertEqual(self.client.post(path, json=payload(view), headers=headers).status_code, 422)
        headers["Idempotency-Key"] = "broken"
        broken = self.client.post(path, content='{"csv_text":"confidential"', headers=headers)
        self.assertEqual(broken.status_code, 422)
        self.assertNotIn("confidential", broken.text)
        headers["Content-Type"] = "text/plain"
        self.assertEqual(self.client.post(path, content="{}", headers=headers).status_code, 415)
        for changes in (dict(csv_text="confidential raw statement"),
                        dict(csv_text="X" * (256 * 1024 + 1)), dict(unknown="confidential"),
                        dict(settings=dict(view["settings"], gst_ppm=True)),
                        dict(settings=dict(view["settings"], gst_ppm=-1))):
            error = self.post(path, payload(view, **changes), 422)
            self.assertNotIn("confidential", str(error))
        self.post(path, payload(view, csv_text="X" * (320 * 1024)), 413)
        self.assertEqual(self.get()["history"], [])

    def test_accepted_large_import_is_processed_without_browser_polling(self):
        self.start()
        view = self.get()
        csv_text = view["csv_template"] + "".join(
            f"{view['trade_date']},X{i},O{i},INFY,SELL,1,100.00,\n" for i in range(101))
        job = self.post(BASE + "/import", payload(view, csv_text=csv_text), 202)
        self.assertEqual(job["status"], "queued")
        deadline = monotonic() + 30
        while monotonic() < deadline:
            result = self.get(f"{BASE}/batches/{job['id']}")
            if result["status"] != "queued":
                break
            sleep(0.1)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["summary"]["exceptions"], 101)
        self.assertEqual(self.book.read()["revision"], 0)

    def test_team_session_roles_and_key_denial(self):
        self.start(team=True)
        self.buy()
        view = self.get()
        self.assertTrue(view["team"])
        self.assertTrue(view["can_configure"])
        api_key = self.post("/api/v1/keys", dict(label="Paper view", scopes=["paper"]), 201)["token"]
        for role in ("trader", "auditor", "analyst"):
            self.post("/api/v1/auth/users", dict(username=role + "1", role=role,
                                                 password=self.password), 201)
        self.login("trader1")
        trader = self.get()
        self.assertTrue(trader["can_import"])
        self.assertFalse(trader["can_configure"])
        self.post(BASE + "/settings", {}, 403)
        body = payload(trader, csv_text=trader["csv_template"].replace(",BUY,2,", ",BUY,1,"))
        self.post(BASE + "/preview", body)
        batch = self.post(BASE + "/import", body)
        self.assertEqual(self.get("/api/v1/cases")["items"][0]["id"], batch["case_id"])
        detail = f"{BASE}/batches/{batch['id']}"
        self.login("auditor1")
        self.assertFalse(self.get()["can_import"])
        self.assertEqual(self.get(detail)["actor"], "trader1")
        for operation in ("/settings", "/preview", "/import"):
            self.post(BASE + operation, body, 403)
        for path in (BASE, detail):
            response = self.client.get(path, headers={"Authorization": "Bearer " + api_key})
            self.assertEqual(response.status_code, 403)
        self.login("analyst1")
        self.get(BASE, 403)
        self.get(detail, 403)
