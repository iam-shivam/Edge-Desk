"""Parent transaction costs and controlled comparisons on fictional liquidity."""
from collections import Counter, defaultdict

from edgedesk.settlement import charges
from edgedesk.trading import slicing
from edgedesk.trading.execution_quality import _bps
from edgedesk.trading.matching import OrderBook


def analyze(parent, by_order):
    """Each filled share pays execution costs once. Only the parent can miss shares."""
    sign = 1 if parent["side"] == "BUY" else -1
    decision = parent["mid2"]
    count = value = fees = timing = trading = 0
    coverage = True
    rows = []
    components = Counter()
    for slot in parent["timeline"]:
        fills = by_order.get(slot["order_id"], [])
        units = sum(f["qty"] for f in fills)
        gross = sum(f["amount"] for f in fills)
        fee = sum(f["fee"] for f in fills)
        for fill in fills:
            components.update(fill["components"])
        mid = slot["mid2"]
        if units:
            if mid and decision:
                timing += sign * (mid-decision) * units
                trading += sign * (2*gross-mid*units)
            else:
                coverage = False
        count += units
        value += gross
        fees += fee
        rows.append(dict(slot, filled=units, cumulative=count, fees=fee,
                         vwap=gross/units if units else None, value=gross))
    if count != parent["filled"] or value != parent["value"]:
        raise ValueError("Parent totals differ from the settlement fills.")
    remaining = parent["qty"]-count
    closed = parent["status"] in ("CANCELLED", "FILLED")
    cost = sign*(2*value-decision*count) if decision else None
    missed = shortfall = None
    if closed and decision and (not remaining or parent["mark"] is not None):
        missed = sign * (2*parent["mark"]-decision) * remaining if remaining else 0
        shortfall = cost + missed + fees*2
    return dict(parent, timeline=rows, fees=fees, components=dict(components),
                fill_pct=round(100*count/parent["qty"], 2), remaining=remaining,
                execution_cost2=cost, timing2=timing if coverage and decision else None,
                trading2=trading if coverage and decision else None, opportunity2=missed,
                shortfall2=shortfall, vwap=value/count if count else None,
                slippage_bps=_bps(cost, decision*count) if decision and count else None,
                shortfall_bps=_bps(shortfall, decision*parent["qty"]) if shortfall is not None else None)


def _scenario(market, slots, path):
    """Exogenous market snapshots, independent of every simulated customer order.

    All strategies see the very same queues, observed flow, decision and end mark.
    Price impact lasts through a single slice. No customer volume enters POV.
    """
    result = [(market, 0)]
    volume = 0
    for i in range(1, slots+1):
        offset = {"RISE":5*i, "FALL":-5*i, "FLAT":0}[path]
        anchor = min(100_000_000, max(1, market["anchor"] + offset))
        book = OrderBook(anchor)
        book.replenish(i)
        _, _, prints = book.submit("BUY" if i % 2 else "SELL", 1 + i*7 % 12)
        volume += sum(t["qty"] for t in prints)
        result.append((book.external(), volume))
    return result


def benchmark(cmd, market, weights, profile, rates, version, day, path):
    """A read-only comparison. All legs use the same price/time matcher and fee engine."""
    slicing.validate(cmd)
    scenario = _scenario(market, cmd["slots"], path)
    results = []
    for strategy in ("IMMEDIATE", *slicing.STRATEGIES):
        p = dict(cmd, strategy=strategy, weights=weights, profile=profile, index=0, timeline=[], filled=0,
                 value=0, mid2=slicing.midpoint2(market), mark=scenario[-1][0]["anchor"])
        fills = []
        for i, (snapshot, volume) in enumerate(scenario):
            if strategy == "IMMEDIATE":
                if i:
                    break
                target = size = cmd["qty"]
            elif i:
                target, size = slicing.decision(p, snapshot, volume)
            else:
                continue
            order = i+1 if size else None
            p["timeline"].append(dict(slot=i, elapsed=i*cmd["interval"], qty=size, order_id=order,
                                      target=target, mid2=slicing.midpoint2(snapshot), volume=volume))
            p["index"] = i
            if not size:
                continue
            book = OrderBook.restore(snapshot, [])
            _, _, legs = book.submit(cmd["side"], size, cmd["price"], "IOC", order)
            for leg in legs:
                amount = leg["qty"]*leg["price"]
                p["filled"] += leg["qty"]
                p["value"] += amount
                fills.append(dict(id=str(len(fills)+1), order_id=order, trade_date=day,
                                  side=cmd["side"], symbol=cmd["symbol"], qty=leg["qty"],
                                  price=leg["price"], amount=amount))
        p["status"] = "FILLED" if p["filled"] == p["qty"] else "CANCELLED"
        by_order = defaultdict(list)
        for fill, line in zip(fills, charges.calculate(fills, rates)["lines"], strict=True):
            by_order[fill["order_id"]].append(dict(fill, fee=line["total"],
                components={k:line[k] for k in charges.COMPONENTS}))
        results.append(analyze(p, by_order))
    return dict(results=results, path=path, profile=profile, settings_version=version,
                decision2=slicing.midpoint2(market), mark=scenario[-1][0]["anchor"],
                volume=scenario[-1][1], simulated=True)
