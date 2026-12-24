"""Offline coverage of the five-minute session boundary and import format."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from edgedesk.paths import EXAMPLES
import unittest

from edgedesk.backtesting import replay_data as data
from edgedesk.market.research import IST, STEP


START = datetime(2025, 2, 14, 9, 15, tzinfo=IST)
END = START + 75 * STEP
CSV = (EXAMPLES / "replay.example.csv").read_text(encoding="utf8")


def feed(stamp=START):
    return [[stamp + i * STEP, 100.005, 102, 99.99, 100.004, 125.0] for i in range(75)]


class ReplayDataTests(unittest.TestCase):
    def test_closed_bar_cutoff_and_paise(self):
        rows = feed(START.astimezone(timezone.utc))
        self.assertEqual(data.sessions(rows, END - timedelta(microseconds=1)), {})
        day, = data.sessions(rows, END.astimezone(timezone.utc)).values()
        self.assertEqual(day[0], dict(time=START.isoformat(), open=10001, high=10200,
                                     low=9999, close=10000, volume=125))
        self.assertEqual(day[-1]["time"], "2025-02-14T15:25:00+05:30")
        self.assertEqual(len(day), 75)
        self.assertEqual(rows[0][1], 100.005)
        with self.assertRaises(ValueError):
            data.sessions(rows, END.replace(tzinfo=None))

    def test_do_not_stitch_partial_or_bad_feed_days(self):
        previous = feed(START - timedelta(days=1))
        cases = [feed()[:-1], feed()[1:], feed() + feed()[-1:],
                 feed()[:12] + feed()[13:], feed(START + timedelta(days=1)),
                 feed(START + STEP), feed(START + timedelta(seconds=1)), feed()[::-1]]
        for col, value in [(1, False), (2, 100.004), (3, 0), (4, float("nan")),
                           (4, Decimal("NaN")), (5, -1), (5, 1.2), (5, 10**12 + 1)]:
            rows = feed()
            rows[19][col] = value
            cases.append(rows)
        for i, invalid in enumerate(cases):
            with self.subTest(case=i):
                self.assertEqual(list(data.sessions(previous + invalid, END + timedelta(days=2))),
                                 ["2025-02-13"])

    def test_csv_matches_demo_and_mutation_is_isolated(self):
        day = data.parse_csv("\ufeff" + CSV, END)
        self.assertEqual(day, data.demo("RELIANCE")["2025-02-14"])
        example = data.demo("RELIANCE")
        example["2025-02-14"][0]["open"] = 0
        self.assertEqual(day, data.demo("RELIANCE")["2025-02-14"])
        with self.assertRaises(ValueError):
            data.demo("OTHER")

    def test_price_and_volume_boundaries_and_local_ist(self):
        lines = CSV.replace(":00+05:30,", ",").splitlines()
        lines[1] = "2025-02-14T09:15,0.01,1000000,0.01,10,0"
        lines[2] = "2025-02-14T09:20:00,11,11,11,11,1000000000000"
        bars = data.parse_csv("\r\n".join(lines), END)
        self.assertEqual(bars[0]["open"], 1)
        self.assertEqual(bars[0]["volume"], 0)
        self.assertEqual(bars[0]["high"], 100000000)
        self.assertEqual(bars[1]["volume"], 10**12)

    def test_csv_requires_one_realizable_session(self):
        lines = CSV.splitlines()
        cases = ["", "\n".join(lines[:-1]), CSV + lines[-1], CSV + "\n", "z"*32769,
                 CSV.replace("time,", "date,"), CSV.replace("09:20", "09:15"),
                 CSV.replace("2025-02-14", "2025-02-15"), CSV.replace("2025-02-14", "2025-02-30"),
                 CSV.replace("2025-02-14", "2025-02-13", 1), CSV.replace("09:15", "09:17"),
                 CSV.replace("+05:30", "+06:00"), CSV.replace("T09:15:00", "T09:15:59"),
                 CSV.replace("T09:15", '"T09:15').replace("2025-", '"2025-', 1)]
        for i, text in enumerate(cases):
            with self.subTest(case=i), self.assertRaises(ValueError):
                data.parse_csv(text, END + timedelta(days=3))
        with self.assertRaises(ValueError):
            data.parse_csv(CSV, END - timedelta(seconds=1))

    def test_corrupt_price_or_volume_discards_entire_csv(self):
        header, _, rest = CSV.split("\n", 2)
        for col, invalid in [(1, "NaN"), (1, "1.000"), (1, "1e1"), (1, "0"), (1, "-3"),
                             (2, "1000001"), (2, "9.99"), (3, "10.01"), (4, "12"),
                             (4, "1,000"), (5, "3.0"), (5, "1000000000001"), (5, "-1"), (5, "")]:
            row = [START.isoformat(), "10", "11", "9", "10", "100"]
            row[col] = invalid
            with self.subTest(column=col, value=invalid), self.assertRaises(ValueError):
                data.parse_csv(header + "\n" + ",".join(row) + "\n" + rest, END)


if __name__ == "__main__":
    unittest.main()
