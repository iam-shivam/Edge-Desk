"""Join completed daily bars by trading date and run independent research modules."""
from datetime import date
from math import isfinite

from edgedesk.analytics import pairs_lab
from edgedesk.analytics import portfolio_lab
from edgedesk.analytics import risk_paths
from edgedesk.derivatives import vol_models

HORIZONS = (21, 63, 126)


def align(series, symbols):
    """Never forward-fill or quietly change the requested investment universe."""
    if len(symbols) < 2 or len(set(symbols)) != len(symbols):
        raise ValueError("Choose at least two distinct stocks.")
    missing = [s for s in symbols if not series.get(s)]
    if missing:
        raise ValueError("Missing daily data for " + ", ".join(missing) + ". No symbols dropped.")
    mapping = {}
    for symbol in symbols:
        rows = {}
        for bar in series[symbol]:
            stamp, close = bar[0], bar[4]
            day = stamp.date() if hasattr(stamp, "date") else stamp
            if not isinstance(day, date) or day in rows:
                raise ValueError("Invalid or duplicate trading date for " + symbol)
            if type(close) not in (float, int) or not isfinite(close) or close <= 0:
                raise ValueError("Invalid adjusted close for " + symbol)
            rows[day] = close
        mapping[symbol] = rows
    calendars = [set(m) for m in mapping.values()]
    common = sorted(set.intersection(*calendars))
    skipped = sorted(d.isoformat() for d in set.union(*calendars).difference(common))
    prices = {s: [mapping[s][d] for d in common] for s in symbols}
    return [d.isoformat() for d in common], prices, skipped


def build(series, cost, symbols):
    """Use one clock for every stock. Keep failures visible in the saved report."""
    symbols = list(symbols)
    errors = []
    result = dict(universe=symbols, cost=cost, errors=errors, simulations={})
    try:
        dates, prices, skipped = align(series, symbols)
    except ValueError as exc:
        errors.append(str(exc))
        return result
    result.update(count=len(dates), excluded=len(skipped), start=dates[0] if dates else None,
                  end=dates[-1] if dates else None)
    if skipped and dates and skipped[-1] > dates[-1]:
        errors.append(f"Incomplete latest data through {skipped[-1]}. Studies end at {dates[-1]}.")
    # Retain one spare close for valuations before today's close. Do not
    # bridge known holes in the shared calendar when creating risk inputs.
    if len(dates) >= 253 and not any(day > dates[-253] for day in skipped):
        size = 254 if len(dates) > 253 and not any(day > dates[-254] for day in skipped) else 253
        result["risk_history"] = dict(dates=dates[-size:],
                                      prices={s: values[-size:] for s, values in prices.items()})

    def ready(name, size):
        if len(dates) < size:
            errors.append(f"{name} needs {size} common adjusted closes. Found {len(dates)}.")
            return False
        gaps = [day for day in skipped if dates[-size] < day < dates[-1]]
        if gaps:
            errors.append(f"{name} paused. Incomplete prices on {len(gaps)} dates "
                          f"inside the study window, starting {gaps[0]}.")
            return False
        return True

    if ready("Pairs research", pairs_lab.TRAIN + pairs_lab.TEST):
        try:
            result["pairStudy"] = pairs_lab.analyze(dates, prices, cost)
        except (ValueError, ArithmeticError) as exc:
            errors.append("Pairs study unavailable · " + str(exc))
    if ready("Volatility research", vol_models.CLOSES):
        studies = result["vol_models"] = {}
        for symbol in symbols:
            try:
                studies[symbol] = vol_models.study(dates, prices[symbol])
            except (ValueError, ArithmeticError) as exc:
                studies[symbol] = {"error": str(exc)}
            if "error" in studies[symbol]:
                errors.append(f"Volatility research · {symbol} · {studies[symbol]['error']}")
    if not ready("Portfolio research", portfolio_lab.REQUIRED):
        return result
    portfolio = portfolio_lab.optimize(dates, prices, cost)
    if "error" in portfolio:
        errors.append("Allocation and scenarios unavailable · " + portfolio["error"])
        return result
    result["portfolio"] = portfolio
    # Locate the calibration window by its recorded dates, independently of
    # entry lag or test length. No holdout returns may enter the bootstrap.
    start = dates.index(portfolio["train_start"])
    stop = dates.index(portfolio["train_end"]) + 1
    training = {s: values[start:stop] for s, values in prices.items()}
    for name, model in portfolio["models"].items():
        runs = {}
        for horizon in HORIZONS:
            try:
                runs[str(horizon)] = risk_paths.simulate(training, model["weights"], horizon=horizon)
            except (ValueError, ArithmeticError) as exc:
                errors.append(f"{name} · {horizon} sessions · {exc}")
        if runs:
            result["simulations"][name] = runs
    return result
