"""Offline, read-only derivatives API tests against a temporary paper account."""
import gc
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    import sqlalchemy
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for optional API tests") from exc

from edgedesk.web.paper_api import API, create_app
from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.market.research import IST


BASE = "/api/v1/derivatives/"
ORIGIN = "http://127.0.0.1:8787"
CONTRACT = dict(kind="CE", spot=25000, strike=25000, days=7, rate=6, dividend=1.2)
CHAIN = dict(symbol="NIFTY", spot=25000, rate=6, dividend=1.2, as_of="2026-01-06T15:30",
             csv_text="expiry,strike,ce_ltp,pe_ltp\n"
                      "2026-01-13,25000,225,205\n2026-01-20,25000,311,276\n")


class DerivativesApiTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        engine = database_engine(Path(directory) / "paper.sqlite3")
        if os.name == "nt":
            # LIFO cleanup: close the client and pool, then release cyclic
            # SQLite cursor references before Windows removes the database.
            self.addCleanup(gc.collect)
        self.addCleanup(engine.dispose)
        now = datetime(2026, 1, 6, 15, 30, tzinfo=IST)
        self.store = PaperStore(engine, clock=lambda: now)
        app = create_app(store=self.store, run_dashboard=False)
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.headers = {"Origin": ORIGIN, "X-Edge-CSRF": self.client.get(API).json()["csrf"]}
        self.before = self.store.read()

    def tearDown(self):
        self.assertEqual(self.store.read(), self.before)

    def post(self, path, body):
        response = self.client.post(BASE + path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_price_and_inverse_use_percentages_and_rupees(self):
        price = self.post("price", CONTRACT | {"iv": 16})
        self.assertAlmostEqual(price["price"], 232.52245, delta=0.005)
        self.assertAlmostEqual(price["delta"], 0.52086, delta=0.0001)
        self.assertAlmostEqual(price["gamma"], 0.000719, delta=0.00001)
        self.assertAlmostEqual(price["theta"], -17.43374, delta=0.005)
        self.assertAlmostEqual(price["vega"], 13.78959, delta=0.005)
        self.assertAlmostEqual(price["rho"], 2.45270, delta=0.005)
        put = self.post("price", CONTRACT | {"kind": "PE", "premium": 209.524635})
        self.assertAlmostEqual(put["iv"], 16, delta=0.001)
        self.assertLess(put["delta"], 0)

    def test_chain_by_expiry(self):
        data = self.post("chain", CHAIN)
        self.assertEqual((data["symbol"], data["spot"]), ("NIFTY", 25000))
        self.assertEqual([(c["expiry"], c["days"]) for c in data["chains"]],
                         [("2026-01-13", 7), ("2026-01-20", 14)])
        row = data["chains"][0]["rows"][0]
        self.assertEqual(row["strike"], 25000)
        for side, premium in (("ce", 225), ("pe", 205)):
            self.assertEqual(row[side]["premium"], premium)
            quote = self.post("price", CONTRACT | {"kind": side.upper(), "premium": premium})
            self.assertAlmostEqual(row[side]["iv"], quote["iv"], delta=0.01)

    def test_invalid_inputs(self):
        for body in (CONTRACT, CONTRACT | {"iv": 16, "premium": 225},
                     CONTRACT | {"iv": 16, "days": 0}, CONTRACT | {"premium": 26000}):
            response = self.client.post(BASE + "price", json=body, headers=self.headers)
            self.assertEqual(response.status_code, 422, response.text)
        for changes in ({"symbol": "UNKNOWN"}, {"csv_text": "invalid"}):
            response = self.client.post(BASE + "chain", json=CHAIN | changes, headers=self.headers)
            self.assertEqual(response.status_code, 422, response.text)

    def test_request_protections(self):
        for path, body in (("price", CONTRACT | {"iv": 16}), ("chain", CHAIN)):
            for headers in ({}, self.headers | {"Origin": "https://other.example"},
                            self.headers | {"Sec-Fetch-Site": "cross-site"}):
                response = self.client.post(BASE + path, json=body, headers=headers)
                self.assertEqual(response.status_code, 403, response.text)
