"""Loopback-only FastAPI tests against an isolated SQLite account and saved risk jobs."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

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
from edgedesk.risk.risk_api import BASE
from edgedesk.web import terminal


ORIGIN = "http://127.0.0.1:8787"
PORTFOLIOS = BASE + "/portfolios"
RETRY = BASE + "/retry"
SHOCK = dict(spot_pct=-5, iv_pp=3, days=1)
EQUITY = dict(kind="EQ", symbol="INFY", units=5, entry=102.37, spot=103.25)
OPTION = dict(kind="CE", symbol="NIFTY", units=-25, entry=218.21, spot=25000,
              strike=25000, iv=15, rate=6, dividend=1.2, expiry="2026-01-13")
MANUAL = dict(name="Private basket 427", origin="manual", cash=10000, costs=25,
              positions=[EQUITY], shock=SHOCK)
STRATEGY = dict(name="Private spread 527", origin="strategy", quote_source="Imported CSV",
                as_of="2026-01-06T10:00:00+00:00", cash=25000, costs=35, shock=SHOCK,
                positions=[OPTION, OPTION | dict(strike=25100, units=25, entry=176)])
PAPER = dict(name="Private paper book 627", origin="paper", shock=SHOCK)


class RiskApiTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        engine = database_engine(Path(temp) / "portfolio.sqlite3")
        self.addCleanup(engine.dispose)
        self.now = datetime(2026, 1, 6, 11, 45, tzinfo=IST)
        self.book = PaperStore(engine, clock=lambda: self.now)
        # Step through individual claims without racing the assertions.
        app = create_app(store=self.book, run_dashboard=False, run_risk_worker=False)
        self.worker = app.state.risk_worker
        self.risks = app.state.risks
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.enterContext(patch.dict(terminal.STATE, {"source": "demo", "quant": {}}))
        overview = self.client.get(BASE)
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.headers.get("cache-control"), "no-store")
        self.assertFalse(overview.json()["worker"])
        self.headers = {"Origin": ORIGIN, "X-Edge-CSRF": overview.json()["csrf"]}
        self.ledger = self.book.read()

    def tearDown(self):
        self.assertEqual(self.book.read(), self.ledger)
        self.assertTrue(self.book.reconcile()["ok"])

    def save(self, body, key="request-1", code=202):
        response = self.client.post(PORTFOLIOS, json=body, headers=self.headers | {"Idempotency-Key": key})
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def detail(self, receipt):
        url = f"{PORTFOLIOS}/{receipt['portfolio_id']}?version={receipt['version']}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["job_id"], receipt["job_id"])
        self.assertNotIn("history", result["payload"])
        return result

    def paper_action(self, action, key, **args):
        response = self.client.post(f"{API}/{action}", json=args,
                                    headers=self.headers | {"Idempotency-Key": key})
        self.assertEqual(response.status_code, 200, response.text)
        self.ledger = self.book.read()

    def test_host_origin_csrf_and_size_guards(self):
        self.assertEqual(self.client.get(BASE, headers={"Host": "elsewhere.invalid"}).status_code, 403)
        self.assertEqual(self.client.get(BASE, headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        headers = self.headers | {"Idempotency-Key": "guard"}
        for route, body in ((PORTFOLIOS, MANUAL), (RETRY, {"job_id": 1})):
            for rejected in ({}, headers | {"Origin": "https://elsewhere.invalid"},
                             headers | {"X-Edge-CSRF": "wrong"}, headers | {"Sec-Fetch-Site": "cross-site"}):
                response = self.client.post(route, json=body, headers=rejected)
                self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.client.post(PORTFOLIOS, json=MANUAL, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post(PORTFOLIOS, content="{}", headers=headers).status_code, 415)
        self.save(MANUAL | {"name": "x" * 16384}, code=413)
        self.assertEqual(self.client.get(BASE).json()["jobs"], [])

    def test_idempotent_save_stale_edits_and_private_results(self):
        receipt = self.save(MANUAL)
        self.assertEqual(self.save(MANUAL), receipt)
        self.save(MANUAL | {"cash": 1}, code=409)
        self.assertEqual(self.detail(receipt)["status"], "queued")
        self.assertTrue(self.worker.run_once())
        report = self.detail(receipt)["report"]
        self.assertEqual(report["nav"], 10000 - 25 + 5 * 103.25)
        self.assertFalse(report["history"]["available"])
        update = MANUAL | dict(portfolio_id=receipt["portfolio_id"], expected_version=1, cash=500)
        edited = self.save(update, "edit")
        self.assertEqual(edited["version"], 2)
        self.save(update, "stale", code=409)
        self.assertEqual(self.save(MANUAL), receipt)
        self.assertEqual(self.detail(receipt)["report"], report)
        overview = self.client.get(BASE).json()
        self.assertEqual(len(overview["portfolios"]), 1)
        self.assertEqual(len(overview["jobs"]), 2)
        self.assertEqual(overview["portfolios"][0]["version"], 2)
        self.assertNotIn("payload", overview["jobs"][0])
        public = self.client.get("/api/state")
        self.assertEqual(public.status_code, 200)
        self.assertNotIn(MANUAL["name"], public.text)
        self.assertNotIn(self.headers["X-Edge-CSRF"], public.text)
        for suffix in ("/123456", f"/{receipt['portfolio_id']}?version=3"):
            self.assertEqual(self.client.get(PORTFOLIOS + suffix).status_code, 404)

    def test_paper_capture_and_lost_response_after_market_change(self):
        self.save(PAPER | {"paper_revision": 0}, code=422)
        self.paper_action("tick", "price", symbol="INFY", price=110019, volume=10)
        self.paper_action("order", "buy", symbol="INFY", side="BUY", kind="MARKET", qty=3)
        self.paper_action("tick", "mark", symbol="INFY", price=110147, volume=10)
        body = PAPER | {"paper_revision": self.ledger["revision"]}
        receipt = self.save(body)
        saved = self.detail(receipt)["payload"]
        self.assertEqual(saved["positions"], [dict(symbol="INFY", kind="EQ", units=3,
                                                   entry=1100.19, spot=1101.47)])
        self.assertEqual(saved["cash"], 100000 - 3300.57)
        self.assertEqual(saved["paper_revision"], self.ledger["revision"])
        self.paper_action("tick", "change", symbol="INFY", price=108000, volume=10)
        self.assertEqual(self.save(body), receipt)
        self.save(body, "new-request", code=409)
        self.assertTrue(self.worker.run_once())
        self.assertFalse(self.worker.run_once())
        detail = self.detail(receipt)
        self.assertEqual(detail["payload"], saved)
        self.assertAlmostEqual(detail["report"]["nav"], 100003.84)

    def test_strategy_replay_reuses_saved_legs_and_clock(self):
        receipt = self.save(STRATEGY)
        self.assertTrue(self.worker.run_once())
        saved = self.detail(receipt)
        self.assertEqual(saved["status"], "done")
        self.assertEqual(saved["payload"]["as_of"], "2026-01-06T15:30:00+05:30")
        self.assertEqual(saved["payload"]["source"], "Imported CSV")
        self.assertEqual(saved["payload"]["positions"][0]["days"], 7)
        self.assertIn("NIFTY", saved["report"]["greeks"])
        self.assertFalse(saved["report"]["history"]["available"])
        replay = dict(origin="replay", name="Shock replay", portfolio_id=receipt["portfolio_id"],
                      expected_version=1, shock=SHOCK)
        next_job = self.save(replay, "replay")
        self.assertTrue(self.worker.run_once())
        rerun = self.detail(next_job)
        self.assertEqual(rerun["payload"]["replay_of"], 1)
        self.assertEqual(saved["report"], rerun["report"])
        self.assertEqual(rerun["version"], 2)
        changed = self.save(replay | dict(expected_version=2, shock=dict(spot_pct=0, iv_pp=0, days=0)),
                            "changed")
        self.assertTrue(self.worker.run_once())
        self.assertEqual(self.detail(changed)["report"]["scenario"]["pnl"], 0)
        self.assertEqual(saved, self.detail(receipt))

    def test_only_completed_closes_are_frozen_and_replayed(self):
        dates = [(self.now.date() + timedelta(days=i)).isoformat() for i in range(-253, 2)]
        series = dict(dates=dates, prices={"INFY": [100] * 252 + [90, 3, 2], "TCS": [5] * 255})
        terminal.STATE["quant"] = {"risk_history": series}
        receipt = self.save(MANUAL)
        series["prices"]["INFY"][-3] = 50
        frozen = self.risks.detail(receipt["portfolio_id"])["payload"]["history"]
        self.assertEqual(frozen["dates"], dates[:-2])
        self.assertEqual(set(frozen["prices"]), {"INFY"})
        self.assertEqual(frozen["prices"]["INFY"][-1], 90)
        self.assertTrue(self.worker.run_once())
        stats = self.detail(receipt)["report"]["history"]
        self.assertTrue(stats["available"])
        self.assertAlmostEqual(stats["losses"][-1], 5 * 103.25 * .1)
        self.assertEqual(stats["end"], dates[-3])
        terminal.STATE["quant"] = {}
        replay = self.save(dict(name="Replay", origin="replay", expected_version=1,
                                portfolio_id=receipt["portfolio_id"], shock=SHOCK), "copy")
        self.assertTrue(self.worker.run_once())
        self.assertEqual(self.detail(replay)["report"]["history"], stats)

    def test_bad_snapshots_are_rejected_before_enqueue(self):
        cases = [
            MANUAL | dict(name="  "), MANUAL | dict(costs=-1), MANUAL | dict(history={}),
            MANUAL | dict(positions=[]), MANUAL | dict(positions=[EQUITY] * 13),
            MANUAL | dict(positions=[EQUITY | dict(symbol="UNKNOWN")]),
            MANUAL | dict(positions=[EQUITY, EQUITY | dict(spot=5)]),
            MANUAL | dict(positions=[OPTION]), MANUAL | dict(paper_revision=0),
            MANUAL | dict(as_of=STRATEGY["as_of"]), MANUAL | dict(expected_version=1),
            MANUAL | dict(shock=SHOCK | dict(spot_pct=-100)), MANUAL | dict(spot="NaN"),
            PAPER, PAPER | dict(paper_revision=0, cash=100), PAPER | dict(origin="replay"),
            STRATEGY | dict(as_of="2026-01-06T10:00"), STRATEGY | dict(quote_source=None),
            STRATEGY | dict(positions=[OPTION | dict(expiry="2026-01-06")]),
            STRATEGY | dict(positions=[OPTION | dict(units=0)]),
            STRATEGY | dict(positions=[OPTION | dict(iv=0)]),
        ]
        for i, body in enumerate(cases):
            with self.subTest(case=i):
                self.save(body, code=422)
        self.assertEqual(self.client.get(BASE).json()["jobs"], [])

    def test_dead_filter_retry_and_background_completion(self):
        receipt = self.save(MANUAL)
        self.risks.max_attempts = 1
        with patch.object(self.worker, "calculate", side_effect=ValueError("private error text")):
            self.assertTrue(self.worker.run_once())
        self.assertEqual(self.detail(receipt)["status"], "dead")
        self.save(STRATEGY, "second")
        dead = self.client.get(BASE + "?dead_only=true")
        self.assertNotIn("private error text", dead.text)
        self.assertEqual([j["job_id"] for j in dead.json()["jobs"]], [receipt["job_id"]])
        request = dict(job_id=receipt["job_id"])
        retry = self.client.post(RETRY, json=request, headers=self.headers)
        self.assertEqual(retry.status_code, 202)
        self.assertEqual(retry.json(), receipt)
        self.assertEqual(self.client.post(RETRY, json=request, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.post(RETRY, json={"job_id": 999}, headers=self.headers).status_code, 404)
        completed = Event()
        original = self.risks.complete

        def notify(claim, report):
            ok = original(claim, report)
            if ok and claim.job_id == receipt["job_id"]:
                completed.set()
            return ok

        with patch.object(self.risks, "complete", side_effect=notify):
            self.worker.start()
            try:
                self.assertTrue(completed.wait(timeout=15))
                self.assertTrue(self.client.get(BASE).json()["worker"])
            finally:
                self.worker.close()
        result = self.detail(receipt)
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["retries"], 1)
        self.assertEqual(self.client.get(BASE + "?dead_only=true").json()["jobs"], [])


if __name__ == "__main__":
    unittest.main()
