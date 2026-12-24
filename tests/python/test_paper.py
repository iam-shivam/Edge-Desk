"""Deterministic offline tests for paper fills and accounting."""

import json
import sqlite3
import unittest
from datetime import datetime, timedelta

from edgedesk.trading.paper import IST, STEP, process, overview

START = datetime(2026, 12, 23, 10, 0, tzinfo=IST)


def bars(start=START, price=100, close=102):
    rows = [[start, 50, 52, 49, 51, 1000]]
    rows.extend([start+i*STEP, price, max(price, close), min(price, close),
                 close if i == 6 else price, 1000] for i in range(1, 7))
    return rows


def signal(start=START, side=1):
    return {"stamp": (start + STEP).isoformat(), "side": side}


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)

    def test_duplicate_and_overlapping_signals(self):
        data = bars()
        for _ in range(2):
            process(self.db, "A", data[:1], signal())
        pending = overview(self.db)["trades"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["status"], "pending")
        self.assertIsNone(pending[0]["entry"])
        process(self.db, "A", data[1:2], signal(START+STEP, -1))
        self.assertEqual(overview(self.db)["trades"][0]["status"], "open")
        self.db.commit()
        process(self.db, "A", data[2:], cost=50)
        process(self.db, "A", data, signal())
        report = overview(self.db)
        self.assertEqual(len(report["trades"]), 1)
        self.assertEqual(report["net"], 190)
        self.assertEqual(report["win"], 100)
        trade = report["trades"][0]
        self.assertEqual([trade[k] for k in ("qty", "entry", "exit", "gross", "fees")],
                         [100, 100, 102, 200, 10])
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper_events").fetchone()[0], 3)
        json.dumps(report, allow_nan=False)

    def test_multiple_symbols_and_drawdown(self):
        data = bars(price=300, close=301)
        for symbol, side in (("A", 1), ("B", -1)):
            process(self.db, symbol, data[:1], signal(side=side))
            process(self.db, symbol, data)
        report = overview(self.db)
        self.assertEqual(report["net"], -19.8)
        self.assertEqual(report["drawdown"], 19.8)
        self.assertEqual(report["closed"], 2)
        self.assertEqual(report["win"], 50)

    def test_gap_and_no_retroactive_fills(self):
        data = bars()
        process(self.db, "A", data[:1], signal())
        process(self.db, "A", data[:3] + data[4:])
        process(self.db, "A", data)
        report = overview(self.db)
        self.assertEqual(report["trades"][0]["status"], "void")
        self.assertTrue(report["trades"][0]["reason"])
        self.assertEqual(report["closed"], 0)
        self.assertIsNone(report["trades"][0]["pnl"])
        process(self.db, "B", data)
        process(self.db, "B", data[:1], signal())
        self.assertEqual(len(overview(self.db)["trades"]), 1)

    def test_session_boundary(self):
        last_start = START.replace(hour=14, minute=55)
        for i in (1, 0):
            t = last_start + i * STEP
            data = bars(t)
            process(self.db, str(i), data[:1], signal(t))
            process(self.db, str(i), data)
        trades = overview(self.db)["trades"]
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["due"], "2026-12-23T15:30:00+05:30")
        process(self.db, "A", bars()[:1], signal())
        process(self.db, "A", bars(START + timedelta(days=1)))
        self.assertEqual(overview(self.db)["closed"], 1)

    def test_invalid_execution_and_insufficient_budget(self):
        for symbol, price in (("A", 10001), ("B", 100)):
            data = bars(price=price)
            if symbol == "B":
                data[1][5] = 0
            process(self.db, symbol, data[:1], signal())
            process(self.db, symbol, data)
        self.assertEqual([r["status"] for r in overview(self.db)["trades"]], ["void", "void"])


if __name__ == "__main__":
    unittest.main()
