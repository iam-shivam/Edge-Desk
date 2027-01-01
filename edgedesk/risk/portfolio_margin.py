"""Fictional long-only margin comparison. Integer paise throughout.

Only filled positions diversify. Buy reservations and instrument add-ons retain
their full charges. These parameters are versioned with the paper journal.
"""
from math import isqrt

# Shocks are losses in basis points on each name. There is no market data here.
SHOCKS = (
    ("Broad sell-off", {"INFY": 1700, "TCS": 1700, "RELIANCE": 1700}),
    ("Technology stress", {"INFY": 2200, "TCS": 2300, "RELIANCE": 600}),
    ("Energy stress", {"INFY": 700, "TCS": 700, "RELIANCE": 2400}),
)


def charge(value, bp):
    return (value * bp + 9999) // 10000


def equivalent(values, correlation):
    """Round the square root up without losing precision on large notionals."""
    total = sum(values)
    numerator = correlation * total**2 + (10000-correlation) * sum(x*x for x in values)
    root = isqrt(numerator // 10000)
    return root + int(root*root*10000 < numerator)


def compare(rows, policy, settings, volatility, assets, cap):
    held = {p["symbol"]: p["market"] for p in rows}
    gross = sum(held.values())
    pooled = equivalent(held.values(), settings["correlation"])
    effective = max(pooled, charge(gross, 8000))
    scenarios = []
    for name, shocks in SHOCKS:
        contributions = {s: charge(value, shocks[s]) for s, value in held.items()}
        scenarios.append(dict(name=name, loss=sum(contributions.values()), losses=contributions))
    worst = max(scenarios, key=lambda row: row["loss"])
    initial, maintenance = policy["initial"], policy["maintenance"]
    normal = charge(effective, min(10000, initial+volatility))
    normal_maintenance = charge(effective, min(10000, maintenance+volatility))
    # Scale the loss floor for maintenance, always rounding the requirement up.
    stressed_maintenance = (worst["loss"]*maintenance + initial-1) // initial
    reserve = sum(p["reserved"] for p in rows)
    concentration = sum(charge(max(0, v-policy["threshold"]), policy["concentration"])
                        for v in held.values())
    liquidity = sum(charge(p["market"], p["liquidity_bp"]) for p in rows)
    addons = reserve + concentration + liquidity
    classic = sum(p["initial"] for p in rows)
    classic_maintenance = sum(p["maintenance"] for p in rows)
    requirement = max(normal, worst["loss"]) + addons
    credit_limit = cap*settings["cap_bp"] // 10000
    classic_credit = sum(min(a["gross"]-a["deduction"], cap) for a in assets)
    credit = sum(min(a["gross"]-a["deduction"], credit_limit) for a in assets)
    return dict(classic=classic, classic_maintenance=classic_maintenance,
                initial=requirement, maintenance=max(normal_maintenance, stressed_maintenance)+addons,
                credit=credit, classic_credit=classic_credit, cap=credit_limit,
                credit_reduction=classic_credit-credit,
                free_change=classic-requirement+credit-classic_credit,
                equivalent=pooled, effective=effective, gross=gross, normal=normal,
                concentration=concentration, liquidity=liquidity, reserves=reserve,
                diversification=charge(gross, min(10000, initial+volatility))-normal,
                scenario_addon=max(0, worst["loss"]-normal), worst=worst["name"],
                worst_loss=worst["loss"], scenarios=scenarios,
                largest_bp=max(held.values(), default=0)*10000//gross if gross else 0)
