"""Reproducible what-if experiments on a frozen, server-observed venue frame."""
from math import ceil
from random import Random
from statistics import mean

from edgedesk.trading import impact, routing, slicing
from edgedesk.trading.matching import OrderBook

VERSION = "depth-response-v1"
STRATEGIES = ("IMMEDIATE", "TWAP", "VWAP", "POV", "ADAPTIVE")
SCENARIOS = ("NORMAL", "THIN", "WIDE", "VOLATILE", "CRASH", "OUTAGE")


def freeze(frame):
    """Keep venue quotes and provenance only. No account or order history."""
    if not frame["book"]["mid2"]:
        raise ValueError("Wait for a two-sided, eligible venue book.")
    return dict(version=VERSION, symbol=frame["symbol"], at=frame["at"],
                mid2=frame["book"]["mid2"], venues=frame["venues"])


def lots(v):
    return [[i, side, level["price"], level["qty"]] for i, (side, level) in enumerate(
        ((s, l) for s, levels in (("BUY", v["bids"]), ("SELL", v["asks"])) for l in levels), 1)]


def path(rng, source, cfg):
    """Generate exogenous shocks once per trial, shared across all schedules."""
    scenario = cfg["scenario"]
    mid = source["mid2"] / 2
    move = 0
    for i in range(cfg["slots"]):
        vol = 4 if scenario == "VOLATILE" else 0.45
        move += round(rng.gauss(0, vol) * mid / 10000)
        if scenario == "CRASH" and i == cfg["slots"] // 2:
            move -= round(mid * .015)
        thin = scenario == "THIN" or (scenario == "CRASH" and i >= cfg["slots"] // 2)
        widen = round(mid * .0006) if scenario == "WIDE" else 0
        sizes = {v: rng.randint(25, 45) if thin else rng.randint(80, 120) for v in routing.VENUES}
        yield move, sizes, widen, rng.randint(25, 75) // (3 if thin else 1)


def books(base, shock, states, scenario):
    move, sizes, widen, _ = shock
    quotes = []
    for v, book in base:
        name = v["venue"]
        if scenario == "OUTAGE" and name == "A":
            continue
        changed = impact.reshape(book, states[name], v["tick"], move=move,
                                 size_pct=sizes[name], widen=widen)
        quotes.append(dict(v, bids=changed.depth("BUY"), asks=changed.depth("SELL"),
                           impact=states[name]))
    return quotes


def trial(cfg, source, strategy, shocks, base, controls):
    # The control receives identical market shocks, with no new customer orders.
    states = {v: {} for v in routing.VENUES}
    qty, side = cfg["qty"], cfg["side"]
    weights, _ = slicing.profile([], cfg["slots"])
    sign = 1 if side == "BUY" else -1
    mid2 = source["mid2"]
    filled = gross = fees = volume = impact_cost = comparable = 0
    trace = []
    for i, shock in enumerate(shocks):
        venues = books(base, shock, states, cfg["scenario"])
        volume += shock[3]
        if strategy == "IMMEDIATE":
            size = qty if i == 0 else 0
        else:
            market = dict(lots=[lot for v in venues for lot in lots(v)])
            parent = dict(cfg, strategy=strategy, weights=weights, index=i, filled=filled)
            _, size = slicing.decision(parent, market, volume)
        net = 0
        if size:
            decision = routing.plan(dict(cfg, qty=size), venues)
            filled += decision["routed"]
            gross += decision["gross"]
            fees += decision["fees"]
            net = sign * decision["routed"]
            for leg in decision["legs"]:
                v = leg["venue"]
                states[v] = impact.pending(states[v], side, leg["qty"])
                # Match the same shares at this venue without prior market impact.
                remaining, cost = leg["qty"], 0
                for level in controls[i][v]["asks" if sign > 0 else "bids"]:
                    take = min(remaining, level["qty"])
                    cost += take * level["price"]
                    remaining -= take
                if not remaining:
                    comparable += leg["qty"]
                    impact_cost += sign * (leg["value"] - cost)
        states = {v: impact.evolve(s, net, cfg["retention"]) for v, s in states.items()}
        trace.append(dict(slot=i+1, sent=size, filled=abs(net), cumulative=filled,
                          shift=impact.shift(states["A"]), move=shock[0]))
    # Mark missed shares at the unaffected end-of-horizon reference price.
    missed = qty - filled
    opportunity = missed * sign * shocks[-1][0]
    cost2 = sign * (2*gross - mid2*filled) + 2*fees
    return dict(filled=filled, missed=missed, fees=fees, gross=gross,
                shortfall_bp=round(10000*(cost2 + 2*opportunity)/(mid2*qty), 4),
                fill_bp=round(10000*cost2/(mid2*filled), 4) if filled else None,
                impact_bp=round(20000*impact_cost/(mid2*comparable), 4) if comparable else None,
                comparable=comparable, trace=trace)


def simulate(source, cfg):
    if source["version"] != VERSION or source["symbol"] != cfg["symbol"]:
        raise ValueError("Incompatible experiment source.")
    rng = Random(cfg["seed"])
    base = []
    for v in source["venues"]:
        if v["eligible"]:
            data = lots(v)
            base.append((v, OrderBook.restore(dict(anchor=source["mid2"]//2,
                                                   sequence=len(data), lots=data), [])))
    samples = {s: [] for s in STRATEGIES}
    for _ in range(cfg["trials"]):
        shocks = list(path(rng, source, cfg))
        controls = [{v["venue"]: v for v in books(base, shock, {k:{} for k in routing.VENUES},
                                                  cfg["scenario"])} for shock in shocks]
        for strategy in STRATEGIES:
            samples[strategy].append(trial(cfg, source, strategy, shocks, base, controls))
    results = []
    for strategy, rows in samples.items():
        costs = sorted(r["shortfall_bp"] for r in rows)
        paired = [r["impact_bp"] for r in rows if r["impact_bp"] is not None]
        paid = [r["fill_bp"] for r in rows if r["fill_bp"] is not None]
        results.append(dict(strategy=strategy, mean_bp=round(mean(costs), 3),
            fill_pct=round(100*mean(r["filled"] for r in rows)/cfg["qty"], 2),
            no_fill=sum(not r["filled"] for r in rows),
            impact_bp=round(mean(paired), 3) if paired else None,
            fill_bp=round(mean(paid), 3) if paid else None,
            example=rows[0], **{"p"+str(p): costs[ceil(p*len(costs)/100)-1] for p in (50,95,99)}))
    return dict(results=results, version=VERSION)
