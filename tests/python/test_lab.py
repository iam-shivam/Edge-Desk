"""Offline checks for the research engine. Run python -B -m unittest test_lab."""

import json
import unittest
from datetime import datetime, timedelta

from edgedesk.analytics.lab import IST, STEP, smart, walk

START = datetime(2022, 1, 3, 9, 15, tzinfo=IST)


def rising(n):
    return [[START + timedelta(days=i), 100+i, 100.6+i, 99+i, 100.5+i, 100]
            for i in range(n)]


class StructureTests(unittest.TestCase):
    def test_detection_time_and_bias(self):
        values = [(100, 105, 95, 101), (101, 106, 94, 102),
                  (102, 110, 90, 103), (103, 106, 94, 102),
                  (102, 105, 95, 102), (102, 111, 100, 108),
                  (108, 113, 101, 112), (103, 113, 87, 89)]
        rows = [[START + i*STEP, *prices, 100] for i, prices in enumerate(values)]
        self.assertEqual(smart(rows[:5])["events"], [])
        events = smart(rows)["events"]
        self.assertEqual([(e["time"], e["kind"]) for e in events],
                         [("09:55", "CHoCH"), ("09:50", "BOS"), ("09:45", "Sweep")])
        self.assertEqual(smart(rows[:-1])["events"], events[1:])

    def test_discontinuity_resets_gap(self):
        rows = [[START + i*STEP, 10+i, 10.4+i, 9.8+i, 10+i] for i in range(3)]
        self.assertEqual(smart(rows)["events"][0]["kind"], "FVG")
        rows[-1][0] += STEP
        self.assertEqual(smart(rows)["events"], [])
        rows[-1][0] += timedelta(days=1)
        self.assertEqual(smart(rows)["events"], [])

    def test_bad_rows(self):
        with self.assertRaises(ValueError):
            smart(rising(2)[::-1])
        rows = rising(1)
        rows[0][4] = float("nan")
        with self.assertRaises(ValueError):
            smart(rows)
        self.assertFalse(smart([])["events"])


class RollingTests(unittest.TestCase):
    def test_train_and_evaluate(self):
        rows = rising(428)
        result = walk(rows, cost=0)
        self.assertEqual(len(result["folds"]), 2)
        self.assertEqual(result["n"], 24)
        self.assertEqual(result["win"], 100)
        self.assertEqual(result["drawdown"], 0)
        self.assertEqual(result["folds"][0]["model"], "20d breakout")
        self.assertEqual(result["benchmark"], round(100 * (rows[-1][4]/rows[302][1] - 1), 2))
        self.assertLess(walk(rows, cost=10)["net"], result["net"])
        json.dumps(result, allow_nan=False)

    def test_selection_uses_only_training(self):
        rows = rising(428)
        baseline = walk(rows)
        for i in range(365, 428):
            rows[i][1:5] = [600-i, 601-i, 598-i, 599-i]
        changed = walk(rows)
        self.assertEqual(changed["folds"][0], baseline["folds"][0])
        self.assertEqual(changed["folds"][1]["model"], "20d breakout")
        self.assertGreater(changed["drawdown"], 0)
        self.assertLess(changed["net"], baseline["net"])

    def test_idle_and_short_histories(self):
        self.assertFalse(walk(rising(364))["folds"])
        rows = rising(365)
        for row in rows:
            row[1:5] = [100, 100, 100, 100]
        idle = walk(rows)
        self.assertEqual(idle["folds"][0]["model"], "Cash")
        self.assertEqual(idle["n"], 0)
        self.assertEqual(idle["net"], 0)
        with self.assertRaises(ValueError):
            walk(rows, cost=-1)


if __name__ == "__main__":
    unittest.main()
