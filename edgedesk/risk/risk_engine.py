"""Deterministic, read-only portfolio repricing in INR, independent of storage.

The caller freezes the input clock, marks, contracts and adjusted prices. Cash
is uninvested cash after trades, before costs. All units are signed and already
include any option multiplier. Inputs use percentage points and calendar days.
"""

from datetime import date
from math import fsum, isfinite

from edgedesk.derivatives import option_math


GREEKS = ("delta", "gamma", "theta", "vega", "rho")
CLOSES = 253


def _finite(x):
    return type(x) in (int, float) and isfinite(x)


def _model(leg, spot, days, iv):
    return option_math.evaluate(leg["kind"], spot, leg["strike"], days / 365,
                                leg["rate"] / 100, leg["dividend"] / 100, iv / 100)


def _base(leg):
    stock = leg["kind"] == "EQ"
    if type(leg["units"]) is not int or leg["units"] == 0 or (stock and leg["units"] < 0):
        raise ValueError("Use nonzero signed units for options and positive shares for equities.")
    if not _finite(leg["entry"]) or leg["entry"] < 0 or not _finite(leg["spot"]) or leg["spot"] <= 0:
        raise ValueError("Provide a nonnegative entry and positive spot.")
    if stock:
        return dict(price=leg["spot"], delta=1, gamma=0, theta=0, vega=0, rho=0)
    if any(not _finite(leg.get(k)) for k in ("days", "iv", "rate", "dividend", "strike")):
        raise ValueError("Option marks require days, IV, rate, yield and strike.")
    return _model(leg, leg["spot"], leg["days"], leg["iv"])


def _shocked_mark(leg, spot_pct, iv_pp, days):
    spot = leg["spot"] * (1 + spot_pct / 100)
    if leg["kind"] == "EQ":
        return spot
    remaining = leg["days"] - days
    if remaining <= 0:
        # Hold the shocked spot through expiry, then hold settlement as cash.
        direction = 1 if leg["kind"] == "CE" else -1
        return max(0, direction * (spot - leg["strike"]))
    iv = leg["iv"] + iv_pp
    if iv <= 0:
        raise ValueError("The IV shock leaves at least one unexpired option with non-positive IV.")
    return _model(leg, spot, remaining, iv)["price"]


def _scenario(legs, positions, nav, spot_pct, iv_pp, days):
    if (not all(_finite(x) for x in (spot_pct, iv_pp, days)) or
            spot_pct <= -100 or days < 0):
        raise ValueError("Use a spot change above −100%, a finite IV shock and nonnegative days.")
    result = dict(spot_pct=spot_pct, iv_pp=iv_pp, days=days, nav=None, pnl=None, pct=None, error=None)
    try:
        impacts = [
            (_shocked_mark(leg, spot_pct, iv_pp, days) - p["mark"]) * leg["units"]
            for leg, p in zip(legs, positions, strict=True)
        ]
        pnl = fsum(impacts)
        pct = 100 * pnl / nav if nav > 0 else None
        if not isfinite(nav + pnl) or (pct is not None and not isfinite(pct)):
            raise ValueError("The scenario is outside the supported numeric range.")
    except ValueError as exc:
        # Never silently value just the positions for which repricing worked.
        result["error"] = str(exc)
        return result, [None] * len(legs)
    result.update(nav=nav + pnl, pnl=pnl, pct=pct)
    return result, impacts


def _tail(losses, confidence):
    """Descending daily losses. VaR is the empirical lower quantile in ascending order.

    Average exactly the specified tail mass, splitting the boundary observation.
    Acerbi and Tasche, section 3, https://arxiv.org/abs/cond-mat/0104295
    """
    count, remainder = divmod(len(losses) * (100 - confidence), 100)
    var = losses[count]
    es = (fsum(losses[:count]) + remainder / 100 * var) / (count + remainder / 100)
    return var, es


def _drawdown(dates, marks):
    """Largest decline from a prior high on a hypothetical fixed-quantity path."""
    if marks[0] <= 0:
        return None, None, None, []
    high, high_at = marks[0], dates[0]
    worst, peak, trough = 0, None, None
    curve = []
    for day, value in zip(dates, marks, strict=True):
        if value > high:
            high, high_at = value, day
        loss = 100 * (high - value) / high
        curve.append(loss)
        if loss > worst:
            worst, peak, trough = loss, high_at, day
    return worst, peak, trough, curve


def _history(history, positions, net_cash, as_of):
    report = dict(available=False, reason=None, source=None, start=None, end=None, sessions=0,
                  var95=None, es95=None, var99=None, es99=None, drawdown_pct=None, peak=None, trough=None)
    if any(row["kind"] != "EQ" for row in positions):
        return dict(report, reason="Historical risk needs equity-only holdings. No option history is assumed.")
    if not history:
        return dict(report, reason="No aligned daily equity history in this snapshot.")

    # Historical simulation uses today's signed exposures for every joint move.
    # https://www.bis.org/publ/bcbsc224.pdf#page=4
    try:
        dates = history["dates"]
        if (not isinstance(dates, list) or len(dates) < CLOSES or
                any(date.fromisoformat(d).isoformat() != d for d in dates) or
                any(a >= b for a, b in zip(dates, dates[1:]))):
            raise ValueError
        if dates[-1] > as_of[:10]:
            return dict(report, reason="History extends beyond the valuation date.")
        exposures = {}
        for p in positions:
            symbol = p["symbol"]
            exposures[symbol] = exposures.get(symbol, 0) + p["value"]
        paths = []
        for symbol, value in exposures.items():
            closes = history["prices"][symbol]
            if not isinstance(closes, list) or len(closes) != len(dates):
                raise ValueError
            path = closes[-CLOSES:]
            if any(not _finite(v) or v <= 0 for v in path):
                raise ValueError
            paths.append((value, path))
        losses = [fsum(value * (1 - path[i] / path[i-1]) for value, path in paths)
                  for i in range(1, CLOSES)]
        levels = [net_cash + fsum(value * (path[i] / path[-1]) for value, path in paths)
                  for i in range(CLOSES)]
        if not all(map(isfinite, losses + levels)):
            raise ValueError
        ranked = sorted(losses, reverse=True)
        var95, es95 = _tail(ranked, 95)
        var99, es99 = _tail(ranked, 99)
        dd, peak, trough, curve = _drawdown(dates[-CLOSES:], levels)
        if not all(isfinite(v) for v in (var95, es95, var99, es99, dd) if v is not None):
            raise ValueError
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return dict(report, reason=f"Need {CLOSES} aligned positive adjusted closes per held stock.")
    return dict(available=True, source=history.get("source"), reason=None, start=dates[-CLOSES],
                end=dates[-1], sessions=CLOSES - 1, var95=var95, es95=es95, var99=var99, es99=es99,
                drawdown_pct=dd, peak=peak, trough=trough, dates=dates[-CLOSES:],
                curve=curve, losses=losses)


def calculate(payload):
    """Revalue a frozen, validated portfolio. No clock, feed or account reads."""
    legs = payload["positions"]
    cash, costs = payload["cash"], payload["costs"]
    if not legs or any(not _finite(v) or v < 0 for v in (cash, costs)):
        raise ValueError("Provide holdings, nonnegative cash and nonnegative costs.")
    positions, sensitivities, gross, spots = [], {}, {}, {}
    for leg in legs:
        symbol, units = leg["symbol"], leg["units"]
        mark = _base(leg)
        if spots.setdefault(symbol, leg["spot"]) != leg["spot"]:
            raise ValueError("Use one spot per underlying for this snapshot.")
        value = units * mark["price"]
        positions.append(dict(symbol=symbol, kind=leg["kind"], units=units, mark=mark["price"],
                              value=value, pnl=units * (mark["price"] - leg["entry"])))
        sensitivities.setdefault(symbol, []).append((units, mark))
        gross[symbol] = gross.get(symbol, 0) + abs(value)
    greeks = {s: {g: fsum(q * mark[g] for q, mark in rows) for g in GREEKS}
              for s, rows in sensitivities.items()}
    market_value = fsum(p["value"] for p in positions)
    gross_value = fsum(gross.values())
    unrealized = fsum(p["pnl"] for p in positions) - costs
    nav = cash - costs + market_value
    if not all(isfinite(x) for x in (gross_value, unrealized, nav)) or any(
            not isfinite(x) for row in greeks.values() for x in row.values()):
        raise ValueError("Position sizes exceed the supported numeric range.")
    concentration = [dict(symbol=s, gross_value=v, pct=100 * (v / gross_value) if gross_value else None)
                     for s, v in sorted(gross.items(), key=lambda row: (-row[1], row[0]))]
    scenario, impacts = _scenario(legs, positions, nav, **payload["shock"])
    for p, impact in zip(positions, impacts, strict=True):
        p["impact"] = impact
    grid = [_scenario(legs, positions, nav, spot, iv, 0)[0]
            for spot in (-10, -5, 0, 5, 10) for iv in (-5, 0, 5)]
    history = _history(payload.get("history"), positions, cash - costs, payload["as_of"])
    warnings = []
    if nav <= 0:
        warnings.append("Base NAV is non-positive. Scenario percentage changes are unavailable.")
    if cash < costs:
        warnings.append("Costs exceed available cash.")
    if any(leg["units"] < 0 for leg in legs):
        warnings.append("Short options are signed liabilities. No broker margin or collateral model is included.")
    if any(leg["kind"] != "EQ" and leg["days"] <= scenario["days"] for leg in legs):
        warnings.append("Expired legs settle at intrinsic value at the shocked spot. Cash earns no interest.")
    if any(cell["error"] for cell in grid):
        warnings.append("Some grid cells cannot be priced. Check the IV and scenario assumptions.")
    if history["available"] and history["drawdown_pct"] is None:
        warnings.append("Drawdown unavailable because the historical path starts at non-positive NAV.")
    return dict(nav=nav, market_value=market_value, gross_value=gross_value, unrealized=unrealized,
                positions=positions, greeks=greeks, concentration=concentration, scenario=scenario,
                grid=grid, history=history, warnings=warnings)
