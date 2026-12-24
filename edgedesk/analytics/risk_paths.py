"""Historical portfolio risk scenarios. Offline, deterministic and order-free.

Moving blocks: Lahiri (1999), https://doi.org/10.1214/aos/1018031117
Tail loss: Acerbi & Tasche (2001), https://arxiv.org/abs/cond-mat/0105191
"""
from math import fsum, isfinite
from random import Random


def _number(value):
    return type(value) in (int, float) and -1e308 <= value <= 1e308


def _daily_factors(prices, weights, block):
    if (not isinstance(prices, dict) or not isinstance(weights, dict)
            or not prices or prices.keys() != weights.keys()):
        raise ValueError("Prices and weights must use the same nonempty symbol set")
    if not all(_number(w) and 0 <= w <= 1 for w in weights.values()):
        raise ValueError("Expected finite long-only weights between 0 and 1")
    total = fsum(weights.values())
    if abs(total - 1) > 0.0001:
        raise ValueError("Portfolio weights must sum to 1")
    size = None
    holdings = []
    for symbol, closes in prices.items():
        if (not isinstance(closes, (list, tuple)) or len(closes) <= block
                or (size is not None and len(closes) != size)):
            raise ValueError("Align close series and supply at least one full block of returns")
        if not all(_number(x) and x > 0 for x in closes):
            raise ValueError("Adjusted closes must be finite positive numbers")
        size = len(closes)
        if weights[symbol]:
            holdings.append((weights[symbol] / total, closes))

    # Constant daily weights make pre-aggregation equivalent to drawing one
    # shared block of dates for every symbol, preserving cross-asset shocks.
    factors = [fsum(w * (c[i] / c[i - 1]) for w, c in holdings)
               for i in range(1, size)]
    if not all(isfinite(x) and x > 0 for x in factors):
        raise ValueError("Daily returns are outside numerical range")
    return factors


def _quantile(ordered, q):
    position = (len(ordered) - 1) * q
    left = int(position)
    if position == left:
        return ordered[left]
    return ordered[left] + (position - left) * (ordered[left + 1] - ordered[left])


def _tail_loss(ordered):
    # Use exactly 5% of the empirical mass, with a fractional boundary path.
    whole, remainder = divmod(len(ordered), 20)
    net = fsum(ordered[:whole]) + ordered[whole] * (remainder / 20)
    return max(0.0, -net / (len(ordered) / 20))


def _histogram(ordered, bins=12):
    """Intervals include the left edge. The final one includes its right edge."""
    low, high = ordered[0], ordered[-1]
    if high == low:
        return [[low, high, len(ordered)]]
    edges = [low + (high - low) * (i / bins) for i in range(bins)] + [high]
    counts = [0] * bins
    k = 0
    for x in ordered:
        while k < bins - 1 and x >= edges[k + 1]:
            k += 1
        counts[k] += 1
    return [[edges[i], edges[i + 1], counts[i]] for i in range(bins)]


def simulate(prices, weights, horizon=63, paths=1500, seed=42, block=5):
    """Resample overlapping consecutive daily returns with replacement.

    Supply aligned, chronological adjusted closes ending at the analysis date
    and weights known on that date. No dates are inferred or filled here.
    Statistics use percent units. The fan is indexed to 100, day 0 included.
    """
    if (any(type(x) is not int or x <= 0 for x in (horizon, paths, block))
            or type(seed) is not int):
        raise ValueError("Use positive integer horizon, paths and block, and an integer seed")
    if horizon > 2520 or paths > 100000 or horizon * paths > 10_000_000:
        raise ValueError("Simulation exceeds the local scenario budget")
    factors = _daily_factors(prices, weights, block)
    starts = len(factors) - block + 1
    rng = Random(seed)
    nav = [100.0] * paths
    peaks = nav.copy()
    drawdowns = [0.0] * paths
    fan = [[0, 100.0, 100.0, 100.0]]
    for day in range(horizon):
        step = day % block
        if not step:
            offsets = [rng.randrange(starts) for _ in range(paths)]
        for j, start in enumerate(offsets):
            value = nav[j] * factors[start + step]
            if not 0 < value < 1e300:
                raise ValueError("Scenario wealth is outside numerical range")
            nav[j] = value
            if value > peaks[j]:
                peaks[j] = value
            else:
                drawdowns[j] = max(drawdowns[j], 100 * (1 - value / peaks[j]))
        ordered = sorted(nav)
        fan.append([day + 1] + [round(_quantile(ordered, q), 6)
                                for q in (0.05, 0.5, 0.95)])

    # Since the initial value is 100, its change equals return in percent.
    returns = [round(value - 100, 10) for value in ordered]
    return {
        "p05": round(_quantile(returns, 0.05), 6),
        "p50": round(_quantile(returns, 0.5), 6),
        "p95": round(_quantile(returns, 0.95), 6),
        "loss_prob": round(100 * sum(r < 0 for r in returns) / paths, 6),
        "dd95": round(_quantile(sorted(drawdowns), 0.95), 6),
        "es95": round(_tail_loss(returns), 6),
        "fan": fan, "histogram": _histogram(returns),
        "horizon": horizon, "paths": paths, "seed": seed,
        "block": block, "history_days": len(factors),
        "note": ("Historical moving blocks with daily rebalancing before costs. "
                 "ES95 is the average loss in the worst 5% of terminal outcomes, "
                 "floored at zero. Scenarios can miss new shocks and regime changes."),
    }
