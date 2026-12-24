"""Exercise replay through FastAPI against private, disposable SQLite stores."""
from datetime import datetime, timedelta
import os
from pathlib import Path
from edgedesk.paths import EXAMPLES
import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
    import sqlalchemy
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt for optional replay API tests") from exc

from edgedesk.web.paper_api import create_app
from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.market.research import IST


ORIGIN = "http://127.0.0.1:8787"
BASE = "/api/v1/replay"
DAY = "2025-02-14"
DEMO = dict(source="demo", symbol="RELIANCE", day=DAY)
CSV = dict(source="csv", symbol="RELIANCE", csv_text=(EXAMPLES / "replay.example.csv").read_text(encoding="utf-8"))
BUY = dict(after=4, action="order", kind="MARKET", side="BUY", qty=1)
FIELDS = ("bars", "summary", "curve", "orders", "fills", "events", "comparison", "stress")


class ReplayApiTests(unittest.TestCase):
    def client_for(self, source):
        engine = database_engine(self.path)
        self.addCleanup(engine.dispose)
        book = PaperStore(engine, source, clock=lambda: datetime(2026, 1, 6, 11, 45, tzinfo=IST))
        app = create_app(source=source, store=book, run_dashboard=False, run_risk_worker=False)
        return book, TestClient(app, base_url=ORIGIN)

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "replay.sqlite3"
        self.book, client = self.client_for("demo")
        self.client = self.enterContext(client)
        self.ledger = self.book.read()
        response = self.client.get(BASE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.info = response.json()
        self.headers = {"Origin": ORIGIN, "X-Edge-CSRF": self.info["csrf"]}

    def tearDown(self):
        self.assertEqual(self.book.read(), self.ledger)
        self.assertTrue(self.book.reconcile()["ok"])

    def post(self, op, body, code=None):
        response = self.client.post(BASE + "/" + op, json=body, headers=self.headers)
        if code is None:
            self.assertIn(response.status_code, (200, 201, 204), response.text[:200])
        else:
            self.assertEqual(response.status_code, code, response.text[:200])
        return response.json() if response.content else None

    def open(self, source=DEMO):
        opened = self.post("open", source)
        self.assertEqual(opened["symbol"], "RELIANCE")
        self.assertEqual(opened["day"], DAY)
        self.assertNotIn("bars", opened)
        self.assertNotIn("csv_text", opened)
        self.assertEqual(len(opened["session"]), 32)
        return opened["session"]

    def test_request_guards_apply_to_all_replay_actions(self):
        self.assertEqual(self.client.get(BASE, headers={"Host": "elsewhere.invalid"}).status_code, 403)
        for op in ("open", "frame", "save", "close", "restore"):
            denied = self.client.post(BASE + "/" + op, json={})
            self.assertEqual(denied.status_code, 403)
        for headers in ({"Origin": "https://elsewhere.invalid"}, {"Sec-Fetch-Site": "cross-site"},
                        {"X-Edge-CSRF": "invalid"}):
            response = self.client.post(BASE + "/open", json=DEMO, headers=self.headers | headers)
            self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post(BASE + "/open", content="{}", headers=self.headers).status_code, 415)
        self.post("open", CSV | dict(csv_text="x" * 100000), 413)
        self.assertEqual(self.client.get(BASE).json()["archive"], [])

    def test_prefix_only_deterministic_fill_and_rewind(self):
        self.assertIn(DAY, self.info["demo"]["RELIANCE"])
        self.assertFalse(self.info["feed"])
        token = self.open()
        plan = dict(session=token, cursor=10, commands=[BUY])
        pending = self.post("frame", plan | dict(cursor=4))
        self.assertEqual(len(pending["bars"]), 4)
        self.assertFalse(pending["fills"])
        first = self.post("frame", plan)
        self.assertEqual(len(first["bars"]), 10)
        self.assertEqual(len(first["curve"]), 10)
        self.assertEqual(first["summary"]["qty"], 1)
        self.assertGreater(first["fills"][0]["bar"], BUY["after"])
        self.assertEqual(self.post("frame", plan | dict(cursor=4)), pending)
        self.assertEqual(self.post("frame", plan), first)
        self.assertEqual(self.client.get(BASE).json()["archive"], [])

    def test_csv_suffix_cannot_change_prefix_or_other_session(self):
        first = self.open(CSV)
        lines = CSV["csv_text"].splitlines()
        for i in range(11, 76):
            lines[i] = lines[i].split(",")[0] + ",9020,9050,9010,9040,1"
        second = self.open(CSV | dict(csv_text="\n".join(lines)))
        self.assertNotEqual(first, second)
        plan = dict(cursor=10, commands=[BUY])
        before = self.post("frame", plan | dict(session=first))
        changed = self.post("frame", plan | dict(session=second))
        for field in FIELDS:
            self.assertEqual(before[field], changed[field], field)
        self.post("close", dict(session=first))
        self.post("frame", plan | dict(session=first), 404)
        still_open = self.post("frame", plan | dict(session=second, cursor=11))
        self.assertEqual(still_open["bars"][-1]["close"], 904000)
        self.assertNotIn(second, self.client.get("/api/state").text)

    def test_archive_survives_reopening_and_remains_account_scoped(self):
        token = self.open(CSV)
        plan = dict(session=token, cursor=10, commands=[BUY])
        expected = self.post("frame", plan)
        key = self.post("save", plan)["id"]
        self.assertEqual(self.post("save", plan)["id"], key)
        self.post("close", dict(session=token))
        _, restarted = self.client_for("demo")
        with restarted as client:
            info = client.get(BASE).json()
            self.assertEqual([r["id"] for r in info["archive"]], [key])
            headers = {"Origin": ORIGIN, "X-Edge-CSRF": info["csrf"]}
            restored = client.post(BASE + "/restore", json=dict(id=key), headers=headers).json()
            self.assertNotEqual(restored["session"], token)
            self.assertNotIn("bars", restored)
            frame = dict(restored["plan"], session=restored["session"])
            actual = client.post(BASE + "/frame", json=frame, headers=headers).json()
            for field in FIELDS:
                self.assertEqual(actual[field], expected[field], field)
        _, separate = self.client_for("public")
        with separate as client:
            info = client.get(BASE).json()
            self.assertEqual(info["archive"], [])
            response = client.post(BASE + "/restore", json=dict(id=key),
                                   headers={"Origin": ORIGIN, "X-Edge-CSRF": info["csrf"]})
            self.assertEqual(response.status_code, 404)

    def test_feed_refresh_cannot_change_an_open_session(self):
        _, public = self.client_for("public")
        start = datetime.fromisoformat(DAY + "T09:15:00+05:30")
        end = start + timedelta(minutes=375)
        rows = [[start + i * timedelta(minutes=5), 20, 21, 19, 20.01, 100] for i in range(75)]
        with public as client:
            library = client.app.state.replay
            library.observe("RELIANCE", rows, end)
            info = client.get(BASE).json()
            self.assertEqual(info["feed"]["RELIANCE"], [DAY])
            headers = {"Origin": ORIGIN, "X-Edge-CSRF": info["csrf"]}

            def open_feed():
                response = client.post(BASE + "/open", json=DEMO | {"source": "feed"}, headers=headers)
                self.assertEqual(response.status_code, 200)
                return response.json()["session"]

            def price(token):
                response = client.post(BASE + "/frame", json=dict(session=token, cursor=1), headers=headers)
                self.assertEqual(response.status_code, 200)
                return response.json()["bars"][0]["close"]

            original = open_feed()
            rows[0][4] = 20.02
            library.observe("RELIANCE", rows, end)
            updated = open_feed()
            self.assertEqual(price(original), 2001)
            self.assertEqual(price(updated), 2002)
            library.observe("RELIANCE", rows[:-1], end)
            self.assertFalse(client.get(BASE).json()["feed"])
            self.assertEqual(price(original), 2001)

    def test_restore_rejects_storage_damage_even_after_the_cursor(self):
        plan = dict(session=self.open(), cursor=10, commands=[BUY])
        key = self.post("save", plan)["id"]
        runs = self.client.app.state.replay.runs
        with self.book.engine.begin() as conn:
            bars = conn.execute(sqlalchemy.select(runs.c.bars).where(runs.c.id == key)).scalar_one()
            # The saved summary would still match because bar 75 is outside this prefix.
            bars[-1]["high"] += 1
            conn.execute(runs.update().where(runs.c.id == key).values(bars=bars))
        self.post("restore", dict(id=key), 409)

    def test_bad_inputs_leave_archive_empty(self):
        for body in (DEMO | dict(symbol="UNLISTED"), DEMO | dict(unexpected=True),
                     CSV | dict(csv_text="time,open,high,low,close,volume\n"),
                     CSV | dict(csv_text=CSV["csv_text"].replace("09:15", "09:20"))):
            with self.subTest(source=body["source"]):
                self.post("open", body, 422)
        self.post("open", DEMO | dict(day="1900-01-01"), 404)
        self.post("restore", dict(id=999), 404)
        session = self.open()
        plan = dict(session=session, cursor=10, commands=[BUY])
        for change in (dict(cursor=0), dict(cursor=76), dict(cursor=True),
                       dict(commands=[BUY | dict(qty=-1)]), dict(commands=[BUY | dict(after=0)]),
                       dict(commands=[BUY | dict(side="TRADE")]), dict(symbol="INFY"),
                       dict(commands=[BUY | dict(after=11)]), dict(model="trend"),
                       dict(commands=[BUY | dict(price=1200)]), dict(commands=[BUY | dict(kind="STOP")])):
            with self.subTest(change=change):
                self.post("save", plan | change, 422)
        self.assertEqual(self.client.get(BASE).json()["archive"], [])


if __name__ == "__main__":
    unittest.main()
