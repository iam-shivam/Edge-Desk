"""Walk-forward research on frozen, validated five-minute replay sessions.

Each symbol starts flat each day with its own fixed budget. Daily test P&L is
additive (no compounding). An explicit time exit attempts to flatten the book.
Unfilled shares are marked at the last close, counted and never given a fake fill.
The comparator is an intraday hold on the same symbols with identical constraints.
"""
from copy import deepcopy
from datetime import date
import hashlib
import json

from edgedesk.backtesting.market_replay import order
from edgedesk.backtesting.replay_data import BAR_COUNT
from edgedesk.backtesting.replay_engine import PENDING, simulate


VERSION = 1
# Fixed iteration order also breaks ties. A candidate never sees other symbols.
HOLD = ("hold", "Day hold", 0, 0)
GRID = (HOLD,
        *(("breakout", f"Range {n}", n, 0) for n in (3, 6, 12)),
        *(("trend", f"MA {n}/{m}", n, m) for n, m in ((3, 9), (5, 15), (8, 21))))
LIMITS = dict(capital=(100_000, 1_000_000_000), fee_bps=(0, 500), slippage_bps=(0, 500),
              participation_bps=(1, 10000), latency=(0, 10), loss_bps=(1, 10000))
TOTALS = ("pnl", "benchmark", "fees", "benchmark_fees", "slippage", "trades", "fills",
          "residual_qty")


def digest(doc):
    """Canonical fingerprint shared by frozen inputs and JSON reports."""
    return hashlib.sha256(json.dumps(doc, allow_nan=False, separators=(",", ":"),
                                     sort_keys=True).encode()).hexdigest()


def _number(value, low, high):
    return type(value) is int and low <= value <= high


def _calendar(payload):
    """The snapshot provider already normalizes OHLCV and IST via replay_data."""
    if type(payload.get("version")) is not int or payload["version"] != VERSION:
        raise ValueError("Unsupported walk-forward version.")
    cfg, sessions = payload["config"], payload["sessions"]
    symbols, models = cfg["symbols"], cfg["models"]
    if (not isinstance(symbols, list) or not 1 <= len(symbols) <= 6
            or any(not isinstance(s, str) or not s or s not in sessions for s in symbols)
            or len(set(symbols)) != len(symbols)):
        raise ValueError("Choose one to six distinct symbols from the snapshot.")
    if (not isinstance(models, list) or not models
            or any(m not in ("hold", "breakout", "trend") for m in models)
            or len(set(models)) != len(models)):
        raise ValueError("Choose distinct replay strategies.")
    if (not _number(cfg["quantity"], 1, 100_000)
            or not all(_number(cfg[k], 1, 90) for k in ("train", "test"))
            or not all(_number(cfg["settings"].get(k), *bounds) for k, bounds in LIMITS.items())):
        raise ValueError("Invalid window, size or execution settings.")
    if any(len(sessions[s]) > 90 for s in symbols):
        raise ValueError("Use at most 90 sessions per symbol.")
    days = sorted(set.intersection(*(set(sessions[s]) for s in symbols)))
    if len(days) < cfg["train"] + cfg["test"]:
        raise ValueError("Insufficient common sessions for one full train and test window.")
    for day in days:
        stamp = date.fromisoformat(day)
        if stamp.isoformat() != day or stamp.weekday() > 4:
            raise ValueError("Expected ISO weekday dates.")
        for symbol in symbols:
            rows = sessions[symbol][day]
            if len(rows) != BAR_COUNT or any(
                    b["time"] != f"{day}T{t//60:02d}:{t%60:02d}:00+05:30"
                    for b, t in zip(rows, range(555, 930, 5))):
                raise ValueError("Expect 75 ordered five-minute bars for each common session.")
    return days


def _signals(bars, candidate, latency):
    """Return completed bar numbers. No new signals too late for a timed exit."""
    model, _, n, m = candidate
    # Queue after this close so the final five openings can process the sale.
    deadline = BAR_COUNT - 5 - latency
    if model == "hold":
        return 1, deadline
    if model == "breakout":
        high, low = max(b["high"] for b in bars[:n]), min(b["low"] for b in bars[:n])
    entry = None
    prefix = [0]
    for i, bar in enumerate(bars[:deadline], 1):
        close = bar["close"]
        prefix.append(prefix[-1] + close)
        if model == "breakout":
            if i <= n:
                continue
            enter, leave = close > high, 2 * close < high + low
        else:
            if i < m:
                continue
            fast_above = m * (prefix[i] - prefix[i-n]) > n * (prefix[i] - prefix[i-m])
            enter, leave = fast_above, not fast_above
        if entry is None:
            if i + 1 + latency > deadline:
                break
            if enter:
                entry = i
        elif leave:
            return entry, i
    return entry, deadline


def _run(bars, candidate, cfg):
    settings = cfg["settings"]
    entry, exit_bar = _signals(bars, candidate, settings["latency"])
    if entry is None:
        return dict(pnl=0, fees=0, slippage=0, trades=0, fills=0, residual_qty=0, executions=[])
    actions = [order(entry, "BUY", cfg["quantity"])]
    at_exit = simulate(bars, actions, settings, exit_bar)
    if at_exit["orders"][0]["status"] in PENDING:
        actions.append(dict(after=exit_bar, action="cancel", order_id=1))
    if at_exit["summary"]["qty"]:
        actions.append(order(exit_bar, "SELL", at_exit["summary"]["qty"]))
    result = simulate(bars, actions, settings, BAR_COUNT)
    summary, fills = result["summary"], result["fills"]
    return dict(pnl=summary["pnl"], fees=summary["fees"], trades=int(bool(fills)),
                slippage=sum(abs(f["price"] - f["open"]) * f["qty"] for f in fills),
                fills=len(fills), residual_qty=summary["qty"],
                executions=[dict(f, time=bars[f["bar"]-1]["time"]) for f in fills])


def _totals(rows):
    return {k: sum(row[k] for row in rows) for k in TOTALS}


def _summarize(report, capital):
    days = report["days"]
    equity = benchmark = peak = capital
    for row in days:
        equity += row["pnl"]
        benchmark += row["benchmark"]
        peak = max(peak, equity)
        row.update(equity=equity, benchmark_equity=benchmark,
                   drawdown_pct=round(100 * (peak - equity) / peak, 6))
    report["summary"] = dict(
        _totals(days), capital=capital, equity=equity, benchmark_equity=benchmark,
        excess=equity - benchmark, return_pct=round(100 * (equity-capital) / capital, 6),
        drawdown_pct=max(row["drawdown_pct"] for row in days),
        test_days=len(days), winning_days=sum(row["pnl"] > 0 for row in days))


def calculate(payload, checkpoint=None, progress=None):
    """Select on rolling net training P&L, then evaluate once on disjoint dates.

    A checkpoint contains full folds only. A worker may durably store each
    callback argument, then resume with it after a crash, including the last fold.
    No worker, clock, random source or database is required by this function.
    """
    days = _calendar(payload)
    cfg = payload["config"]
    symbols, train, test = cfg["symbols"], cfg["train"], cfg["test"]
    total, unused = divmod(len(days) - train, test)
    grid = [c for c in GRID if c[0] in cfg["models"]]
    header = dict(version=VERSION, symbols=list(symbols), common_days=len(days),
                  total_folds=total, unused_days=unused, input_digest=digest(payload))
    report = dict(header, folds=[], days=[])
    if checkpoint is not None:
        report = deepcopy(checkpoint)
        saved_digest = report.pop("digest", None)
        if (saved_digest != digest(report) or any(report.get(k) != v for k, v in header.items())
                or not 1 <= len(report["folds"]) <= total
                or len(report["days"]) != len(report["folds"]) * test):
            raise ValueError("Checkpoint or frozen input mismatch.")
        report["digest"] = saved_digest

    # Results are cached for this calculation only. No candidate can read a
    # future day via this cache because the selection loop uses training keys.
    cache = {}

    def score(symbol, day, candidate):
        key = symbol, day, candidate
        if key not in cache:
            cache[key] = _run(payload["sessions"][symbol][day], candidate, cfg)
        return cache[key]

    for fold in range(len(report["folds"]), total):
        start = fold * test
        training = days[start:start+train]
        testing = days[start+train:start+train+test]
        choices, selected = [], {}
        for symbol in symbols:
            scores = [dict(label=c[1], pnl=sum(score(symbol, d, c)["pnl"] for d in training))
                      for c in grid]
            best = max(range(len(grid)), key=lambda j: scores[j]["pnl"])
            candidate = selected[symbol] = grid[best]
            choices.append(dict(symbol=symbol, model=candidate[0], label=candidate[1],
                                train_pnl=scores[best]["pnl"], scores=scores))
        for day in testing:
            legs = []
            for symbol in symbols:
                c = selected[symbol]
                hold = score(symbol, day, HOLD)
                legs.append(dict(score(symbol, day, c), symbol=symbol, label=c[1],
                                 close=payload["sessions"][symbol][day][-1]["close"],
                                 benchmark=hold["pnl"], benchmark_fees=hold["fees"]))
            report["days"].append(dict(_totals(legs), day=day, fold=fold+1, legs=legs))
        report["folds"].append(dict(
            _totals(report["days"][-test:]), index=fold+1, choices=choices,
            train_start=training[0], train_end=training[-1],
            test_start=testing[0], test_end=testing[-1]))
        _summarize(report, cfg["settings"]["capital"] * len(symbols))
        report.pop("digest", None)
        report["digest"] = digest(report)
        if progress is not None:
            progress(deepcopy(report))
    return report
