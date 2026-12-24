"""Fixed, fictional examples safe to embed in both saved reports and the local dashboard."""
from datetime import date, timedelta
from functools import lru_cache
from math import exp
from random import Random

from edgedesk.derivatives import derivatives
from edgedesk.risk.risk_engine import calculate


def _equities():
    end = date(2025, 2, 14)
    dates = []
    while len(dates) < 253:
        if end.weekday() < 5:
            dates.append(end.isoformat())
        end -= timedelta(days=1)
    dates.reverse()
    rng = Random(3225)
    market = [rng.gauss(.0004, .009) for _ in dates[1:]]
    stocks = [("RELIANCE", 20, 1220, 1280), ("INFY", 12, 1580, 1530),
              ("HDFCBANK", 15, 1470, 1570), ("TCS", 5, 3180, 3320)]
    prices, positions = {}, []
    for symbol, units, entry, spot in stocks:
        path = [spot]
        for move in reversed(market):
            path.append(path[-1] * exp(-move - rng.gauss(0, .010)))
        prices[symbol] = list(reversed(path))
        positions.append(dict(symbol=symbol, kind="EQ", entry=entry, units=units, spot=spot))
    return dict(origin="example", source="Fictional equities", as_of=dates[-1]+"T15:30:00+05:30",
                cash=16000, costs=48, positions=positions, shock=dict(spot_pct=-5, iv_pp=0, days=0),
                history=dict(source="Fictional daily series", dates=dates, prices=prices))


def _options():
    data = derivatives.examples()["NIFTY"]
    chain = data["chains"][2]
    legs = []
    for index, kind, units in [(6,"pe",25), (7,"pe",-25), (9,"ce",-25), (10,"ce",25)]:
        row = chain["rows"][index]
        leg = row[kind]
        legs.append(dict(symbol="NIFTY", kind=kind.upper(), entry=leg["premium"], units=units,
                         strike=row["strike"], spot=data["spot"], expiry=chain["expiry"],
                         days=chain["days"], rate=data["rate"], dividend=data["dividend"], iv=leg["iv"]))
    return dict(origin="example", source="Fictional index options", as_of=data["as_of"],
                cash=30000, costs=50, positions=legs, shock=dict(spot_pct=-3, iv_pp=5, days=7),
                history=None)


@lru_cache(maxsize=1)
def examples():
    results = []
    for name, payload in [("Equity basket", _equities()), ("NIFTY iron condor", _options())]:
        result = calculate(payload)
        # Only publish the example reports and leg assumptions, not raw calibration arrays.
        results.append(dict(name=name, status="done", payload={k:v for k,v in payload.items()
                                                              if k != "history"}, report=result))
    return results
