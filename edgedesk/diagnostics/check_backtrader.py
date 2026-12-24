"""Optional offline parity check against Backtrader 1.9.78.123.

Run python check_backtrader.py [path/to/ohlcv.csv] in a separate environment
with that wheel installed. CSV columns are Date,Open,High,Low,Close,Volume,
with ISO dates, oldest first and consistent adjustments. Numeric input only.
No arguments selects a synthetic path. There are no live broker connections.
"""
import argparse
import csv
from datetime import date, timedelta
from io import StringIO
from math import isclose, isfinite
from pathlib import Path
from typing import NamedTuple

from edgedesk.analytics.experiments import sma_flags


class Bar(NamedTuple):
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float


class Fill(NamedTuple):
    day: date
    size: int  # +1 buys one share, -1 sells one share
    price: float


class Run(NamedTuple):
    fills: list[Fill]
    position: int


COLUMNS = 'Date Open High Low Close Volume'.split()


def example():
    bars = []
    day = date(2024, 1, 1)
    close = 100.0
    while len(bars) < 180:
        if day.weekday() < 5:
            opening = close + 0.25
            close += -1 if 60 <= len(bars) < 120 else 1
            bars.append(Bar(day, opening, max(opening, close) + 1,
                            min(opening, close) - 1, close, 5000))
        day += timedelta(days=1)
    return bars


def read_csv(path):
    bars = []
    with Path(path).open(encoding='utf-8-sig', newline='') as src:
        reader = csv.DictReader(src)
        if any((reader.fieldnames or []).count(k) != 1 for k in COLUMNS):
            raise ValueError('Required columns: ' + ','.join(COLUMNS))
        for row in reader:
            try:
                d = date.fromisoformat(row['Date'])
                o, h, l, c, v = (float(row[k]) for k in COLUMNS[1:])
                if bars and d <= bars[-1].day:
                    raise ValueError('Dates must increase')
                if not (all(map(isfinite, (o, h, l, c, v))) and
                        0 < l <= min(o, c) <= max(o, c) <= h and v >= 0):
                    raise ValueError('Invalid OHLCV')
            except (ValueError, TypeError) as exc:
                raise ValueError(f'Check CSV line {reader.line_num}: {exc}') from exc
            bars.append(Bar(d, o, h, l, c, v))
    if len(bars) < 51:
        raise ValueError('At least 51 daily rows required for the first possible fill.')
    return bars


def native(bars):
    flags = sma_flags([float(b.close) for b in bars], fast=20, slow=50)
    position, fills = 0, []
    # A final close without a following bar cannot generate a fill.
    for long, bar in zip(flags[:-1], bars[1:], strict=True):
        target = int(long)
        if target != position:
            fills.append(Fill(bar.day, target - position, bar.open))
            position = target
    return Run(fills, position)


def independent(bars):
    import backtrader as bt

    class Cross(bt.Strategy):
        def __init__(self):
            self.fast = bt.ind.SMA(self.data.close, period=20)
            self.slow = bt.ind.SMA(self.data.close, period=50)
            self.fills = []

        def next(self):
            if self.fast[0] > self.slow[0]:
                if self.position.size == 0:
                    self.buy(size=1)
            elif self.position.size:
                self.close()

        def notify_order(self, order):
            if order.status == order.Completed:
                event = order.executed
                self.fills.append(Fill(bt.num2date(event.dt).date(), event.size, event.price))
            elif order.status not in (order.Submitted, order.Accepted):
                raise RuntimeError('Simulated fill failure: ' + order.getstatusname())

    buf = StringIO()
    writer = csv.writer(buf)
    writer.writerow(COLUMNS)
    writer.writerows(bars)
    buf.seek(0)
    feed = bt.feeds.GenericCSVData(dataname=buf, name='daily', dtformat='%Y-%m-%d',
                                   datetime=0, open=1, high=2, low=3, close=4,
                                   volume=5, openinterest=-1, timeframe=bt.TimeFrame.Days)
    sim = bt.Cerebro(stdstats=False)
    sim.adddata(feed)
    sim.addstrategy(Cross)
    # Ensure the simulation cannot run out of cash while trading a single share.
    sim.broker.setcash(sum(b.high for b in bars) + 1.0)
    sim.broker.setcommission(commission=0)
    result, = sim.run()
    return Run(result.fills, result.position.size)


def compare(a, b):
    if len(a.fills) != len(b.fills):
        raise ValueError(f'Fill count mismatch: {len(a.fills)} vs {len(b.fills)}')
    for i, (x, y) in enumerate(zip(a.fills, b.fills), start=1):
        if x[:2] != y[:2] or not isclose(x.price, y.price, abs_tol=1e-9, rel_tol=1e-12):
            raise ValueError(f'Fill {i} mismatch: {x} vs {y}')
    if a.position != b.position:
        raise ValueError(f'Final position mismatch: {a.position} vs {b.position}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', nargs='?', type=Path)
    args = parser.parse_args()
    try:
        bars = read_csv(args.csv) if args.csv else example()
        baseline = native(bars)
        compare(baseline, independent(bars))
    except ModuleNotFoundError as exc:
        if exc.name != 'backtrader':
            raise
        parser.exit(2, 'Optional dependency missing. In an isolated environment run '
                    'python -m pip install backtrader==1.9.78.123\n')
    except (OSError, ValueError, RuntimeError, csv.Error) as exc:
        parser.exit(1, f'CHECK FAILED: {exc}\n')
    print(f'PASS | {"CSV" if args.csv else "synthetic"} | {len(bars)} daily rows | '
          f'{len(baseline.fills)} matching next-open fills | final shares {baseline.position}')
    if not baseline.fills:
        print('No trades occurred. Use the synthetic fixture to exercise execution.')


if __name__ == '__main__':
    main()
