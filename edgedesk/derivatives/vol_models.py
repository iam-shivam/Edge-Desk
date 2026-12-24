"""One-session volatility forecasts for completed, adjusted daily closes.

Model references
* RiskMetrics Technical Document, 4th ed., section 5.4 (daily EWMA)
  https://www.msci.com/documents/10199/5915b101-4206-4ba0-aee2-3449d5c7e95a
* Bollerslev (1986), theorem 1 (stationary GARCH)
  https://public.econ.duke.edu/~boller/Published_Papers/joe_86.pdf
* Patton (2011), evaluating variance forecasts with noisy proxies
  https://public.econ.duke.edu/~ap172/Patton_vol_proxies_JoE_2011.pdf
"""

from datetime import date
from math import isfinite, log, sqrt
from statistics import fmean

TRAIN, TEST = 252, 63
WINDOW, DECAY = 20, 0.94
CLOSES = TRAIN + TEST + 1
VAR_FLOOR = 1e-12  # Guard against zero denominators after flat stretches.
ANNUAL_PCT = 100 * sqrt(252)


def _fit_garch(train, target):
    """Variance-targeted Gaussian quasi-likelihood fit on training data only.

    Search shock weight alpha and persistence p = alpha + beta. Normalizing
    squared returns by their training mean makes the initial variance 1 and
    the intercept 1-p. Include the constant variance model as a boundary.
    """
    normalized = [v / target for v in train]

    def objective(alpha, p):
        if not 0 <= alpha <= p <= 0.995:
            return float("inf")
        beta, omega = p - alpha, 1 - p
        h, loss = 1.0, 0.0
        for v in normalized:
            loss += log(h) + v / h
            h = omega + alpha * v + beta * h
        return loss

    coarse = [(0.0, 0.0)]
    for p in (0.05, 0.15, 0.3, 0.5, 0.7, 0.85, 0.92, 0.97, 0.995):
        coarse.extend((p * share, p) for share in (0.025, 0.05, 0.1, 0.2, 0.4, 0.7, 1))
    best = min((objective(a, p), a, p) for a, p in coarse)
    # Bounded refinement keeps latency predictable without an optimizer dependency.
    for step in (0.08, 0.04, 0.02, 0.01, 0.005, 0.0025, 0.00125):
        for _ in range(3):
            loss, a, p = best
            for da in (-step, 0, step):
                for dp in (-step, 0, step):
                    if da or dp:
                        candidate = objective(a + da, p + dp)
                        if candidate < best[0]:
                            best = (candidate, a + da, p + dp)
            if best[0] == loss:
                break
    _, alpha, persistence = best
    return dict(omega=target * (1 - persistence), alpha=alpha,
                beta=persistence - alpha, persistence=persistence)


def _recursive(squares, initial, omega, alpha, beta):
    """Each update through close t forecasts the variance of return t+1."""
    h = initial
    path = []
    for i, v in enumerate(squares, 1):
        h = omega + alpha * v + beta * h
        if i >= TRAIN:
            path.append(h)
    return path


def _evaluate(path, held_out, params):
    # The last forecast has no outcome yet. Drop outcome-only terms from
    # QLIKE so zero-return days remain scoreable with the same model ranking.
    variances = [max(v, VAR_FLOOR) for v in path]
    loss = fmean(log(h) + v / h for h, v in zip(variances[:-1], held_out, strict=True))
    vols = [sqrt(h) * ANNUAL_PCT for h in variances]
    return dict(series=vols[:-1], next=vols[-1], qlike=loss, params=params)


def study(dates, prices):
    """Use the latest 316 aligned closes. Date ranges refer to return dates."""
    if not isinstance(dates, (tuple, list)) or not isinstance(prices, (tuple, list)) or (
            len(prices) != len(dates) or len(prices) < CLOSES):
        return {"error": f"Need at least {CLOSES} aligned daily closes for volatility research."}
    try:
        if any(date.fromisoformat(d).isoformat() != d for d in dates) or any(
                a >= b for a, b in zip(dates, dates[1:])):
            raise ValueError
    except (TypeError, ValueError):
        return {"error": "Use unique trading dates in ascending YYYY-MM-DD order."}
    try:
        if any(type(p) not in (int, float) or not isfinite(p) or p <= 0 for p in prices):
            raise ValueError
    except (ValueError, OverflowError):
        return {"error": "Adjusted closes must be positive finite numbers."}

    dates = dates[-CLOSES:]
    logs = [log(p) for p in prices[-CLOSES:]]
    squares = [(b - a) ** 2 for a, b in zip(logs, logs[1:])]
    train, held_out = squares[:TRAIN], squares[TRAIN:]
    target = fmean(train)
    if target < VAR_FLOOR:
        return {"error": "Insufficient price movement in the training window."}

    params = _fit_garch(train, target)
    garch = _recursive(squares, target, params["omega"], params["alpha"], params["beta"])
    ewma = _recursive(squares, target, 0.0, 1 - DECAY, DECAY)
    historical = [fmean(squares[i-WINDOW:i]) for i in range(TRAIN, len(squares) + 1)]
    return {
        "train": TRAIN, "test": TEST,
        "train_start": dates[1], "train_end": dates[TRAIN],
        "test_start": dates[-TEST], "test_end": dates[-1],
        "dates": dates[-TEST:], "realized": [sqrt(v) * ANNUAL_PCT for v in held_out],
        "models": {
            "Historical 20": _evaluate(historical, held_out, {"window": WINDOW}),
            "EWMA": _evaluate(ewma, held_out, {"decay": DECAY}),
            "GARCH(1,1)": _evaluate(garch, held_out, params),
        },
        "note": (
            "One-session forecasts in annualized % (252 sessions). All models assume zero-mean "
            "log returns. The historical baseline uses 20-session RMS. GARCH coefficients stay "
            "fixed during evaluation. Absolute returns are a noisy volatility proxy. Compare "
            "QLIKE only for the same stock and dates. Lower is better and scores may be negative."
        ),
    }
