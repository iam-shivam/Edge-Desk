"""Core tests require only Python. The cross-engine test is opt-in."""
import csv
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from edgedesk.diagnostics import check_backtrader as check


class CheckTests(unittest.TestCase):
    def test_next_open_and_end(self):
        bars = check.example()
        self.assertEqual(check.native(bars[:50]).fills, [])
        run = check.native(bars)
        self.assertEqual(run.fills[0], check.Fill(bars[50].day, 1, bars[50].open))
        self.assertEqual([f.size for f in run.fills], [1, -1, 1])
        self.assertEqual(run.position, 1)

    def test_input(self):
        with TemporaryDirectory() as td:
            path = Path(td) / 'daily.csv'
            bars = check.example()
            with path.open('w', newline='') as out:
                writer = csv.writer(out)
                writer.writerow(check.COLUMNS)
                writer.writerows(bars)
            self.assertEqual(check.read_csv(path), bars)
            with path.open('a', newline='') as out:
                csv.writer(out).writerow(bars[-1])
            with self.assertRaisesRegex(ValueError, 'Dates must increase'):
                check.read_csv(path)
            path.write_text('Date,Open,High,Low,Close,Volume\n2024-01-05,1,1,1,nan,12')
            with self.assertRaisesRegex(ValueError, 'Invalid OHLCV'):
                check.read_csv(path)

    def test_mismatch(self):
        item = check.native(check.example())
        first = item.fills[0]
        for wrong in [check.Run([], 1), item._replace(position=0),
                      check.Run([first._replace(size=-1)] + item.fills[1:], 1),
                      check.Run([first._replace(price=3.1)] + item.fills[1:], 1),
                      check.Run([item.fills[1]._replace(size=1, price=first.price)] + item.fills[1:], 1)]:
            with self.assertRaises(ValueError):
                check.compare(item, wrong)

    @unittest.skipUnless(find_spec('backtrader'), 'Optional Backtrader wheel not installed')
    def test_backtrader(self):
        bars = check.example()
        for seq in [bars, bars[:51], bars[:110],
                    [x._replace(open=25, high=25, low=25, close=25) for x in bars]]:
            with self.subTest(last=seq[-1].day):
                check.compare(check.native(seq), check.independent(seq))


if __name__ == '__main__':
    unittest.main()
