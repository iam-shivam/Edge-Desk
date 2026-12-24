"""Price structure and rolling out-of-sample tests using completed OHLC bars.

Input rows are (aware_datetime, open, high, low, close, volume) in chronological
order. Callers are responsible for excluding forming bars and choosing a single
instrument with consistent price adjustments. Volume is optional and unused.
The labels describe price geometry only. They cannot establish trader intent.
"""

from datetime import datetime, timedelta, timezone
from math import isfinite
from statistics import fmean, pstdev

IST = timezone(timedelta(hours=5, minutes=30))
STEP = timedelta(minutes=5)
WARMUP, TRAIN, TEST, HOLD = 50, 252, 63, 5
RULES = ("20d breakout", "Trend pullback", "Mean reversion")


def _bars(rows, daily=False):
    """Reject ambiguous ordering or malformed prices instead of interpolating."""
    result = []
    for row in rows:
        t = row[0]
        if not isinstance(t, datetime) or t.utcoffset() is None:
            raise ValueError("Expected timezone-aware timestamps")
        t = t.astimezone(IST)
        if result and (t <= result[-1][0] or
                       (daily and t.date() == result[-1][0].date())):
            raise ValueError("Expected unique ascending bar times")
        o, h, low, c = map(float, row[1:5])
        if not (0 < low <= min(o, c) <= max(o, c) <= h
                and all(map(isfinite, (o, h, low, c)))):
            raise ValueError("Invalid OHLC prices")
        result.append((t, o, h, low, c))
    return result


def smart(bars):
    """Scan only the latest contiguous five-minute session.

    A pivot is the strict high/low of five bars, available after the second
    bar to its right closes. Track the newest confirmed pivot per side.
    A close through a pivot breaks structure (BOS). A break opposite the
    prior break is a change of character (CHoCH). A wick beyond the pivot
    with the body back on the original side is a sweep, once per pivot.
    FVG labels strict separation between the wicks of bars i-2 and i.
    Events are timestamped at detection time, never backdated to the pivot.
    """
    rows = _bars(bars)
    if not rows:
        return {"summary": "No completed five-minute bars.", "events": []}
    first = len(rows) - 1
    while first and rows[first][0].date() == rows[first-1][0].date() \
            and rows[first][0] - rows[first-1][0] == STEP:
        first -= 1
    rows = rows[first:]
    events = []
    levels = {}
    bias = 0
    for i, (t, o, h, low, c) in enumerate(rows):
        stamp = (t + STEP).strftime("%H:%M")
        for side, column in ((1, 2), (-1, 3)):
            if side in levels:
                level, swept = levels[side]
                label = "high" if side > 0 else "low"
                if side * (c - level) > 0:
                    kind = "CHoCH" if bias == -side else "BOS"
                    direction = "Up" if side > 0 else "Down"
                    events.append(dict(time=stamp, kind=kind,
                                       detail=f"{direction} through swing {label} {level:,.2f} at {c:,.2f}"))
                    bias = side
                    del levels[side]
                elif (not swept and side * (rows[i][column] - level) > 0
                      and side * (o - level) <= 0 and side * (c - level) < 0):
                    events.append(dict(time=stamp, kind="Sweep",
                                       detail=f"Wick past swing {label} {level:,.2f}, closed at {c:,.2f}"))
                    levels[side] = (level, True)
            if i >= 4:
                pivot = rows[i-2][column]
                if all(side * (pivot - rows[j][column]) > 0
                       for j in (i-4, i-3, i-1, i)):
                    levels[side] = (pivot, False)
        if i >= 2:
            old_high, old_low = rows[i-2][2:4]
            if low > old_high:
                events.append(dict(time=stamp, kind="FVG",
                                   detail=f"Up gap {old_high:,.2f} to {low:,.2f}"))
            elif h < old_low:
                events.append(dict(time=stamp, kind="FVG",
                                   detail=f"Down gap {h:,.2f} to {old_low:,.2f}"))
    trend = {0: "No confirmed break", 1: "Last break up", -1: "Last break down"}[bias]
    return dict(events=events[::-1],
                summary=f"{rows[-1][0]:%d %b %Y} · {len(rows)} continuous bars · {trend}. "
                        "Swing confirmation requires two bars on each side. Times show detection at close in IST.")


def _signals(rows):
    """At index i, decide on the open of i using information through i-1."""
    signals = [()] * len(rows)
    closes = [b[4] for b in rows]
    highs = [b[2] for b in rows]
    for i in range(WARMUP, len(rows)):
        price = closes[i-1]
        recent = closes[i-20:i]
        signals[i] = (
            price > max(highs[i-21:i-1]),
            price > fmean(closes[i-50:i]) and price < closes[i-2] < closes[i-3],
            price < fmean(recent) - 1.5 * pstdev(recent),
        )
    return signals


def _simulate(rows, signals, start, stop, model, fee):
    """Return marked account factors per close and realized trade returns.

    One unlevered long position at a time. Allocate (1 - fee) of equity at
    entry and charge the entire round trip then. Exit on the fifth close.
    Skip late signals where the full hold would cross a known fold boundary.
    """
    curve, trades = [], []
    equity = 1.0
    i = start
    while i < stop:
        if model is None or i + HOLD > stop or not signals[i][model]:
            curve.append(equity)
            i += 1
            continue
        entry = rows[i][1]
        for j in range(i, i + HOLD):
            curve.append(equity * (1 - fee) * (rows[j][4] / entry))
        trades.append(curve[-1] / equity - 1)
        equity = curve[-1]
        i += HOLD
    return curve, trades


def _metrics(curve, trades):
    peak, dd = 1.0, 0.0
    for equity in curve:
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
    return dict(n=len(trades), net=round(100 * (curve[-1] - 1), 2),
                drawdown=round(100 * dd, 2),
                win=round(100 * sum(x > 0 for x in trades) / len(trades), 2)
                if trades else 0.0)


def walk(bars, cost=10):
    """Select the prior year's highest net-return rule and test the next quarter.

    Test blocks never overlap. Their history may enter later training sets.
    Benchmark is continuous buy-and-hold from the first evaluated open with
    one round-trip charge. Per-fold benchmarks instead reset at each fold.
    Net, max close-to-close drawdown magnitude and win rate are percentages.
    No-trade win fields display 0. No cash yield, leverage or dividends are
    added. Use consistently adjusted candles when handling corporate actions.
    """
    if not 0 <= cost < 10_000:
        raise ValueError("Expected round-trip costs from 0 to below 10,000 bp")
    rows = _bars(bars, daily=True)
    first = WARMUP + TRAIN
    if len(rows) < first + TEST:
        return dict(summary=f"Need {first + TEST} completed daily bars. Received {len(rows)}.",
                    folds=[], n=0, net=None, win=None, drawdown=None, benchmark=None)
    fee = cost / 10_000
    signals = _signals(rows)
    folds, curve, trades = [], [], []
    for start in range(first, len(rows) - TEST + 1, TEST):
        stop = start + TEST
        winner, best = None, 1.0
        comparison = []
        for m, name in enumerate(RULES):
            fit, fit_trades = _simulate(rows, signals, start - TRAIN, start, m, fee)
            if len(fit_trades) >= 5 and fit[-1] > best:
                best, winner = fit[-1], m
            comparison.append(dict(model=name, train_n=len(fit_trades),
                                   train_net=round(100 * (fit[-1] - 1), 2)))
        for m, candidate in enumerate(comparison):
            candidate.update(_metrics(*_simulate(rows, signals, start, stop, m, fee)))
        marked, realized = _simulate(rows, signals, start, stop, winner, fee)
        capital = curve[-1] if curve else 1.0
        curve.extend(capital * value for value in marked)
        trades.extend(realized)
        folds.append(dict(
            period=f"{rows[start][0]:%Y-%m-%d} – {rows[stop-1][0]:%Y-%m-%d}",
            model=RULES[winner] if winner is not None else "Cash",
            benchmark=round(100 * ((1 - fee) * rows[stop-1][4] / rows[start][1] - 1), 2),
            models=comparison, **_metrics(marked, realized)))
    result = _metrics(curve, trades)
    return dict(
        summary=f"{len(folds)} out-of-sample blocks of {TEST} sessions. "
                f"Best positive net return over the prior {TRAIN} sessions with ≥5 trades, otherwise cash. "
                f"Next open to fifth close, long only, {cost:g} bp round trip. "
                f"{len(rows)-stop} final bars outside complete blocks.",
        folds=folds, benchmark=round(100 * ((1 - fee) * rows[stop-1][4] / rows[first][1] - 1), 2),
        **result)
