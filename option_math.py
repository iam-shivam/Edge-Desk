"""European Black–Scholes–Merton analytics, in rupees per underlying unit.

Time is ACT/365 years. Annual volatility, continuously compounded risk-free
rate and continuous dividend yield are fractions. No market data is fetched.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import erfc, exp, isfinite, log, log1p, pi, sqrt, ulp


def _number(name: str, value: float) -> float:
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        try:
            if isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError(f"{name} must be a finite number")


@dataclass(frozen=True)
class _Market:
    sign: int
    root_t: float
    discount_q: float
    asset: float
    cash: float
    log_moneyness: float
    lower: float
    upper: float


def _market(kind, spot, strike, years, rate, dividend) -> _Market:
    if kind not in ("CE", "PE"):
        raise ValueError("kind must be CE or PE")
    sign = 1 if kind == "CE" else -1
    spot = _number("spot", spot)
    strike = _number("strike", strike)
    years = _number("years", years)
    rate = _number("rate", rate)
    dividend = _number("dividend", dividend)
    if spot <= 0 or strike <= 0 or years < 0:
        raise ValueError("spot and strike must be positive and years cannot be negative")
    try:
        discount_q = exp(-dividend * years)
        asset = spot * discount_q
        cash = strike * exp(-rate * years)
    except OverflowError as exc:
        raise ValueError("discount factor out of range") from exc
    if not (0 < asset < float("inf") and 0 < cash < float("inf")):
        raise ValueError("discounted spot or strike out of range")
    gap = asset - cash
    log_m = log1p(gap / cash) if abs(gap) < 0.5 * cash else log(asset) - log(cash)
    lower = max(0.0, sign * gap)
    upper = asset if sign == 1 else cash
    return _Market(sign, sqrt(years), discount_q, asset, cash, log_m, lower,
                   upper if years else lower)


def bounds(kind, spot, strike, years, rate, dividend) -> tuple[float, float]:
    """Return no-arbitrage limits. Both equal intrinsic value at expiry."""
    market = _market(kind, spot, strike, years, rate, dividend)
    return market.lower, market.upper


def _cdf(x: float) -> float:
    return 0.5 * erfc(-x / sqrt(2.0))


def _price(m: _Market, width: float) -> tuple[float, float, float]:
    # width is the standard deviation over the full remaining life.
    center = m.log_moneyness / width
    d1, d2 = center + width / 2, center - width / 2
    # Value the out-of-the-money side and add the parity term for the other.
    # This preserves small tail probabilities when the normal CDF rounds to 1.
    side = 1 if m.asset <= m.cash else -1
    extra = side * (m.asset * _cdf(side * d1) - m.cash * _cdf(side * d2))
    return min(m.upper, m.lower + max(0.0, extra)), d1, d2


def evaluate(kind, spot, strike, years, rate, dividend, sigma) -> dict[str, float]:
    """Return price and spot Greeks for a long option before expiry.

    Theta is per elapsed calendar day. Vega and rho are per percentage point
    of volatility and rate. Delta and gamma are with respect to rupee spot.
    For expiry or zero volatility, use the lower price from bounds().
    """
    m = _market(kind, spot, strike, years, rate, dividend)
    sigma = _number("sigma", sigma)
    width = sigma * m.root_t
    if width <= 0 or not isfinite(width):
        raise ValueError("years and sigma must be positive with finite total volatility")
    price, d1, d2 = _price(m, width)
    density = exp(-0.5 * d1 * d1) / sqrt(2 * pi)
    n1 = m.sign * _cdf(m.sign * d1)
    n2 = m.sign * _cdf(m.sign * d2)
    result = {
        "price": price,
        "delta": m.discount_q * n1,
        "gamma": m.discount_q * density / spot / width,
        "theta": (-m.asset * density * sigma / (2 * m.root_t)
                  + dividend * m.asset * n1 - rate * m.cash * n2) / 365,
        "vega": m.asset * density * m.root_t / 100,
        "rho": m.cash * n2 * years / 100,
    }
    if not all(isfinite(v) for v in result.values()):
        raise ValueError("Greek out of numerical range")
    return result


def implied_vol(kind, premium, spot, strike, years, rate, dividend) -> float:
    """Invert an interior market price by bisection, returning annualized sigma.

    Reject prices on or within rounding noise of a bound. In those cases a
    small change in the quote can make the inferred volatility indeterminate.
    """
    m = _market(kind, spot, strike, years, rate, dividend)
    premium = _number("premium", premium)
    if not m.root_t:
        raise ValueError("implied volatility requires positive time to expiry")
    tolerance = 32 * ulp(m.upper)
    if min(premium - m.lower, m.upper - premium) <= tolerance:
        raise ValueError("premium must lie strictly inside the no-arbitrage bounds")
    # Solve in total standard deviation so short maturities need no arbitrary
    # annualized volatility cap. At width 32 even ATM is at its upper bound
    # to double precision.
    low, high = 0.0, 1.0
    while high < 32 and _price(m, high)[0] < premium:
        high *= 2
    for _ in range(80):
        width = (low + high) / 2
        price = _price(m, width)[0]
        if price < premium:
            low = width
        else:
            high = width
        if price == premium or high - low <= 4 * ulp(width):
            break
    sigma = width / m.root_t
    if not isfinite(sigma) or abs(price - premium) > tolerance:
        raise ValueError("implied volatility could not be resolved reliably")
    return sigma
