"""Long-only allocation research on aligned daily adjusted closes.

Use 252 training returns, execute one close later and hold for 126 returns.
The caller supplies the common trading calendar and a fixed universe.
Portfolio variance follows https://docs.mosek.com/portfolio-cookbook/markowitz.html
"""

from datetime import date
from math import fsum, isfinite, sqrt
from statistics import covariance, stdev

TRAIN, TEST = 252, 126
REQUIRED = TRAIN + TEST + 2
SHRINK = 0.10


def _inverse(vol, cap):
    """Allocate in inverse proportion to volatility, redistributing excess."""
    weights = [0.0] * len(vol)
    free = list(range(len(vol)))
    while free:
        scale = (1 - fsum(weights)) / fsum(1 / vol[i] for i in free)
        limited = [i for i in free if scale / vol[i] > cap]
        if not limited:
            for i in free:
                weights[i] = scale / vol[i]
            break
        for i in limited:
            weights[i] = cap
            free.remove(i)
    return weights


def _minimum(cov, cap):
    """Solve min w'Cov w subject to 0 <= w_i <= cap and sum(w) = 1.

    Transfer capital between the most unequal feasible marginal risks. A
    nonpositive marginal improvement for every such transfer is the first
    order optimality condition for this convex problem.
    """
    ix = range(len(cov))
    weights = [1 / len(ix)] * len(ix)
    tolerance = 1e-10 * max(cov[i][i] for i in ix)
    marginal = [fsum(a * b for a, b in zip(row, weights)) for row in cov]
    for _ in range(10000):
        i = max((k for k in ix if weights[k] > 1e-14), key=marginal.__getitem__)
        j = min((k for k in ix if weights[k] < cap - 1e-14), key=marginal.__getitem__)
        gap = marginal[i] - marginal[j]
        if gap <= tolerance:
            return weights
        curvature = cov[i][i] + cov[j][j] - 2 * cov[i][j]
        step = min(weights[i], cap - weights[j], gap / curvature)
        weights[i] -= step
        weights[j] += step
        for k in ix:
            marginal[k] += step * (cov[k][j] - cov[k][i])
    raise ValueError("Minimum variance solver failed to converge.")


def _score(symbols, weights, cov, hold, cost):
    if abs(fsum(weights) - 1) > 1e-9 or min(weights) < 0:
        raise ValueError("Invalid allocation.")
    variance = fsum(a * b * cov[i][j] for i, a in enumerate(weights)
                    for j, b in enumerate(weights))
    # Fractional units fixed at entry. Reserve the buy fee from the budget.
    fee = cost / 20000
    units = [w / path[0] for w, path in zip(weights, hold)]
    gross = [fsum(u * p for u, p in zip(units, day)) for day in zip(*hold)]
    curve = [100 * mark / (1 + fee) for mark in gross[1:]]
    curve[-1] *= 1 - fee
    if any(not isfinite(mark) or mark <= 0 for mark in curve):
        raise ValueError("Invalid portfolio valuation.")
    peak, dd = 100, 0
    for mark in [100 / (1 + fee), *curve]:
        peak = max(peak, mark)
        dd = max(dd, 1 - mark / peak)
    moves = [b / a - 1 for a, b in zip(gross, gross[1:])]
    if not all(map(isfinite, moves)):
        raise ValueError("Invalid holding period returns.")
    realized = 100 * sqrt(252) * stdev(moves)
    estimate = 100 * sqrt(252) * sqrt(max(0, variance))
    if not all(map(isfinite, (realized, estimate))):
        raise ValueError("Invalid portfolio volatility.")
    return dict(weights=dict(zip(symbols, weights)), curve=curve,
                net=curve[-1] - 100, dd=100 * dd, vol=realized, est_vol=estimate)


def optimize(dates, prices, cost=10):
    """Return JSON-ready research metrics or a short error on unusable input.

    Cost is total round-trip basis points. Weights and cap are fractions.
    Net return, drawdown magnitude and annualized volatilities are percentages.
    The curve excludes the initial 100 and includes the final sale.
    """
    try:
        if not isinstance(prices, dict) or len(prices) < 2:
            raise ValueError("Select at least two symbols.")
        symbols = list(prices)
        if any(not isinstance(s, str) or not s.strip() for s in symbols):
            raise ValueError("Invalid symbol.")
        if len(dates) < REQUIRED or any(len(p) != len(dates) for p in prices.values()):
            raise ValueError(f"Need at least {REQUIRED} aligned adjusted closes per symbol.")
        window = dates[-REQUIRED:]
        if (any(date.fromisoformat(d).isoformat() != d for d in window)
                or any(a >= b for a, b in zip(window, window[1:]))):
            raise ValueError("Use unique ascending ISO dates.")
        cost = float(cost)
        if not 0 <= cost < 10000:
            raise ValueError("Invalid round-trip cost in basis points.")
        paths = [list(map(float, p[-REQUIRED:])) for p in prices.values()]
        if any(not isfinite(p) or p <= 0 for path in paths for p in path):
            raise ValueError("Adjusted closes must be positive and finite.")

        returns = [[p[t] / p[t-1] - 1 for t in range(1, TRAIN+1)] for p in paths]
        cov = [[covariance(a, b) for b in returns] for a in returns]
        if any(not isfinite(v) for row in cov for v in row):
            raise ValueError("Invalid training covariance.")
        n = len(symbols)
        vol = [sqrt(cov[i][i]) for i in range(n)]
        if min(vol) < 1e-12:
            raise ValueError("Training needs varying daily returns for every symbol.")
        corr = [[max(-1, min(1, c / (vol[i] * vol[j]))) for j, c in enumerate(row)]
                for i, row in enumerate(cov)]
        # Shrink off-diagonals only for optimization. Report sample risk for
        # every model on the same unmodified covariance matrix.
        stable = [[c if i == j else (1 - SHRINK) * c for j, c in enumerate(row)]
                  for i, row in enumerate(cov)]
        cap = .35 if n >= 4 else 1.5 / n
        allocation = {"Equal weight": [1 / n] * n,
                      "Inverse volatility": _inverse(vol, cap),
                      "Minimum variance": _minimum(stable, cap)}
        if any(max(w) > cap + 1e-10 for w in allocation.values()):
            raise ValueError("Allocation exceeds entry cap.")
        hold = [p[TRAIN+1:] for p in paths]
        models = {name: _score(symbols, w, cov, hold, cost)
                  for name, w in allocation.items()}
        return dict(symbols=symbols, models=models, corr=corr, cap=cap, cost=cost,
                    train=TRAIN, test=TEST, train_start=window[0], train_end=window[TRAIN],
                    test_start=window[TRAIN+1], test_end=window[-1],
                    note=f"Long only, {cap:.0%} entry cap. Minimum variance uses 10% "
                         f"diagonal shrinkage. Buy at the next close, hold fractional "
                         f"units, sell at the final close. {cost:g} bps round trip. "
                         "Annualized volatility uses gross returns and 252 sessions.")
    except (TypeError, ArithmeticError, KeyError, IndexError):
        return {"error": "Check the aligned daily dates, prices and costs."}
    except ValueError as exc:
        return {"error": str(exc)}
