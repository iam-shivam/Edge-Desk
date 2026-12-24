"""Pair-by-pair statistical arbitrage research with a frozen holdout.

The two-step residual test follows MacKinnon, sections 2 and 3
https://www.econ.queensu.ca/working_papers/papers/qed_wp_1227.pdf
We simulate our own *approximate* null for this exact sample size, no trend,
intercept in the levels regression, no constant or extra lags in the residual
regression. The model assumes I(1) log prices with iid Gaussian innovations
under the null. Serial dependence, breaks, or a different integration order
can invalidate the screen. No integration pretest or automated orders.
"""

from bisect import bisect_right
from datetime import date
from functools import lru_cache
from itertools import accumulate, combinations, pairwise
from math import comb, isfinite, log, sqrt
from random import Random
from statistics import StatisticsError, correlation, fmean

TRAIN, TEST = 252, 126
TRIALS, SEED = 3999, 51024
ENTRY, TARGET, STOP, MAX_HOLD = 2.0, 0.5, 3.5, 20


def _fit(y, x):
    """Fit y = intercept + beta*x + spread. Always use the same orientation."""
    mx, my = fmean(x), fmean(y)
    dx = [v - mx for v in x]
    xx = sum(u * u for u in dx)
    if xx < 1e-20:
        return None
    beta = sum(u * (v - my) for u, v in zip(dx, y)) / xx
    intercept = my - beta * mx
    residuals = [v - my - beta * u for u, v in zip(dx, y)]
    return beta, intercept, residuals


def _residual_test(residuals):
    """OLS t statistic for rho=1 in e[t] = rho*e[t-1] + noise."""
    lag = residuals[:-1]
    xx = sum(u * u for u in lag)
    if xx < 1e-20:
        return None
    rho = sum(u * v for u, v in pairwise(residuals)) / xx
    errors = sum((v - rho * u)**2 for u, v in pairwise(residuals))
    if errors < 1e-20:
        return None
    se = sqrt(errors / (len(lag) - 1) / xx)
    return (rho - 1) / se, rho


@lru_cache(maxsize=1)
def _null():
    """Refit the hedge for each null pair. Ordinary DF cutoffs do not apply."""
    rng = Random(SEED)

    def walk():
        return list(accumulate(rng.gauss(0, 1) for _ in range(TRAIN)))

    stats = []
    for _ in range(TRIALS):
        _, _, residuals = _fit(walk(), walk())
        statistic, _ = _residual_test(residuals)
        stats.append(statistic)
    return tuple(sorted(stats))


def _simulate(dates, a, b, pa, pb, z, beta, cost):
    """Next-close fills and fixed quantities, with unit gross at each entry.

    Each trade allocates gross 1/(1+beta) to A and beta/(1+beta) to B.
    Cost in round-trip bps is split across actual opening and closing gross.
    No borrow, funding, dividends beyond the adjustment, or margin model.
    """
    fee = cost / 20000
    cash = peak = 100.0
    dd = 0.0
    direction = 0
    marks, trades = [], []
    wins = 0
    last = len(dates) - 1
    for i, day in enumerate(dates):
        # Observe the first holdout close before taking any action.
        if i and i < last and not direction and cash > 0 and ENTRY <= abs(z[i-1]) < STOP:
            direction = 1 if z[i-1] < 0 else -1
            start = i
            gross_a = cash / (1 + beta)
            gross_b = cash - gross_a
        equity = cash
        if direction:
            value_a = gross_a * (pa[i] / pa[start])
            value_b = gross_b * (pb[i] / pb[start])
            pnl = direction * ((value_a - gross_a) - (value_b - gross_b))
            equity = cash * (1 - fee) + pnl
            reason = None
            if i > start:
                if direction * z[i-1] >= -TARGET:
                    reason = "Mean reversion"
                elif direction * z[i-1] <= -STOP:
                    reason = "Spread stop"
                elif i - start >= MAX_HOLD:
                    reason = "Time limit"
                elif i == last:
                    reason = "Final close"
            if reason:
                equity -= fee * (value_a + value_b)
                long, short = (a, b) if direction > 0 else (b, a)
                wins += equity > cash
                trades.append(dict(signal=dates[start-1], entry=dates[start], exit=day,
                                   side=f"Long {long} / Short {short}",
                                   net=round(100 * (equity / cash - 1), 4), reason=reason))
                cash = equity
                direction = 0
        if not isfinite(equity):
            raise ValueError("Nonfinite pair equity")
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
        marks.append(round(equity, 4))
    return dict(curve=marks, trades=trades, simulated=True, net=round(cash - 100, 2),
                dd=round(100 * dd, 2), count=len(trades),
                win=round(100 * wins / len(trades), 1) if trades else None)


def _pair(dates, a, b, pa, pb, family, cost):
    y, x = list(map(log, pa[:TRAIN])), list(map(log, pb[:TRAIN]))
    try:
        corr = correlation([v - u for u, v in pairwise(y)], [v - u for u, v in pairwise(x)])
    except StatisticsError:
        corr = None
    row = dict(a=a, b=b, correlation=corr, beta=None, intercept=None, df=None,
               pvalue=None, p_adjusted=None, half_life=None, z=None, eligible=False,
               reason="Degenerate training series", simulated=False, spread_z=[None] * TEST,
               curve=[], trades=[], net=None, dd=None, count=0, win=None)
    fit = _fit(y, x)
    if not fit:
        return row
    beta, intercept, residuals = fit
    row.update(beta=beta, intercept=intercept)
    sigma = sqrt(fmean(v * v for v in residuals))
    test = _residual_test(residuals)
    if not test or sigma < 1e-10:
        return row

    df, rho = test
    pvalue = (1 + bisect_right(_null(), df)) / (TRIALS + 1)
    adjusted = min(1.0, pvalue * family)
    half_life = log(0.5) / log(rho) if 0 < rho < 1 else None
    failures = []
    if beta <= 0:
        failures.append("Nonpositive hedge ratio")
    if adjusted > 0.05:
        failures.append("Adjusted p > 0.05")
    if half_life is None or not 1 <= half_life <= 30:
        failures.append("Half-life outside 1–30 sessions")

    pa, pb = pa[TRAIN:], pb[TRAIN:]
    z = [(log(u) - intercept - beta * log(v)) / sigma for u, v in zip(pa, pb)]
    row.update(df=df, pvalue=pvalue, p_adjusted=adjusted, half_life=half_life,
               z=z[-1], spread_z=z, eligible=not failures,
               reason=" · ".join(failures) if failures else "Passed training screen")
    if beta > 0:
        row.update(_simulate(dates, a, b, pa, pb, z, beta, cost))
    return row


def analyze(dates, prices, cost=10):
    """Use the last 378 aligned adjusted closes. No imputation or pair reselection."""
    if not isfinite(cost) or not 0 <= cost < 10000:
        raise ValueError("Expected round-trip cost in [0, 10000) bps")
    result = dict(train=TRAIN, test=TEST, train_start=None, train_end=None, test_start=None,
                  test_end=None, test_dates=[], pairs=[], cost=cost, trials=TRIALS, seed=SEED)
    size = TRAIN + TEST
    if len(dates) < size or len(prices) < 2:
        return dict(result, note=f"Need {size} common adjusted closes for at least two symbols.")
    if any(date.fromisoformat(day).isoformat() != day for day in dates) or any(
            u >= v for u, v in pairwise(dates)):
        raise ValueError("Expected strictly increasing ISO session dates")
    data = {}
    for symbol, series in prices.items():
        if len(series) != len(dates):
            raise ValueError("Each price series must match the common dates")
        data[symbol] = list(map(float, series[-size:]))
        if any(not isfinite(p) or p <= 0 for p in data[symbol]):
            raise ValueError("Expected finite positive adjusted closes")
    holdout = list(dates[-TEST:])
    family = comb(len(data), 2)
    result.update(train_start=dates[-size], train_end=dates[-TEST-1], test_start=holdout[0],
                  test_end=holdout[-1], test_dates=holdout, family=family,
                  note="Training screen uses a simulated residual DF test with iid Gaussian "
                       "random walks, Bonferroni p ≤ 0.05, positive beta and 1–30 session "
                       "half-life. All valid positive-beta simulations are exploratory. "
                       "Next-close fills at 2 ≤ |z| < 3.5, exits at 0.5 toward the mean, "
                       "3.5 adverse, 20 sessions or final close. Borrow and margin omitted.")
    result["pairs"] = [_pair(holdout, a, b, data[a], data[b], family, cost)
                       for a, b in combinations(sorted(data), 2)]
    return result
