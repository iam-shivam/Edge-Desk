"""Independent fictional venues and deterministic, fee-aware paper routing.

Each book is a distinct stream in the existing exchange journal. The @
prefix is outside the public symbol alphabet. Prices and fees are in paise.
"""
from collections import defaultdict
from datetime import datetime, timedelta

from edgedesk.trading import impact
from edgedesk.trading.matching import OrderBook

VENUES = {
    "A": dict(tick=5, fee_ppm=32, latency_ms=180, fill_pct=99),
    "B": dict(tick=10, fee_ppm=7, latency_ms=740, fill_pct=94),
    "C": dict(tick=1, fee_ppm=64, latency_ms=375, fill_pct=97),
}
MODES = ("OPEN", "OFFLINE", "STALE", "ACK_LOSS")
POLICIES = ("COST", "BALANCED", "SPEED", "LIQUIDITY")
LIVE = {"OPEN", "PARTIAL"}
MAX_AGE = 5000


def stream(symbol, venue):
    if venue not in VENUES or not symbol or len(symbol) > 27:
        raise ValueError("Unknown venue or instrument.")
    return f"@{venue}:{symbol}"


def instrument(key):
    return key[3:] if key.startswith("@") else key


def ladder(anchor, venue, step=0, sequence=0):
    """Cancel and requote external lots on a venue's own tick grid."""
    tick = VENUES[venue]["tick"]
    offset = ord(venue) - ord("A")
    book = OrderBook(anchor)
    book.sequence = sequence
    for side in ("BUY", "SELL"):
        sign = -1 if side == "BUY" else 1
        gap = (1, 2, 3)[offset] + (step*(offset+1) + (sign == -1)) % 4
        start = anchor + sign * gap
        start += (-start) % tick if sign > 0 else -(start % tick)
        for level in range(6):
            px = start + sign * tick * level
            if 0 < px <= 100_000_000:
                size = 2 + (step*3 + level + 2*offset + sign) % 4 + level*2
                book.submit(side, size, px, "GTC")
    return book


def quote(venue, market, seq, mode, at, now):
    book = OrderBook.restore(market, [])
    age = max(0, int((datetime.fromisoformat(now)-datetime.fromisoformat(at)).total_seconds()*1000))
    status = "STALE" if age > MAX_AGE and mode != "OFFLINE" else mode
    return dict(venue=venue, seq=seq, at=at, age_ms=age, mode=mode, status=status,
                eligible=status in ("OPEN","ACK_LOSS"), bids=book.depth("BUY"), asks=book.depth("SELL"),
                **VENUES[venue])


def consolidated(venues):
    result = {}
    for side in ("bids","asks"):
        levels = defaultdict(dict)
        for v in venues:
            if v["eligible"]:
                for level in v[side]:
                    levels[level["price"]][v["venue"]] = level["qty"]
        result[side] = [dict(price=px, qty=sum(levels[px].values()), venues=levels[px])
                        for px in sorted(levels, reverse=side=="bids")]
    result["mid2"] = (result["bids"][0]["price"]+result["asks"][0]["price"]
                      if result["bids"] and result["asks"] else None)
    return result


def fee(value, rate):
    return (value*rate+500_000)//1_000_000


def plan(cmd, venues, excluded=()):
    """Rank executable price levels. Group selected quantities into one IOC per venue."""
    buy = cmd["side"] == "BUY"
    sign = 1 if buy else -1
    policy = cmd["policy"]
    if policy not in POLICIES:
        raise ValueError("Choose a routing policy.")
    candidates, skipped = [], {}
    venues = sorted(venues, key=lambda v:v["venue"])
    if len({v["venue"] for v in venues}) != len(venues):
        raise ValueError("Duplicate venue snapshot.")
    for v in venues:
        name = v["venue"]
        if not v["eligible"] or name in excluded:
            skipped[name] = v["status"] if not v["eligible"] else "Already attempted"
            continue
        inside = False
        scarcity = impact.penalty(v, cmd["side"], cmd["qty"]) if policy == "LIQUIDITY" else 0
        for level in v["asks" if buy else "bids"]:
            px = level["price"]
            if sign*(px-cmd["price"]) > 0:
                break
            inside = True
            # Integer millionths of a paisa per share, lower is better.
            cost = px * (sign*1_000_000 + v["fee_ppm"])
            risk = v["latency_ms"]*10_000 + (100-v["fill_pct"])*500_000
            rank = (v["latency_ms"] if policy == "SPEED" else 0,
                    cost + (risk if policy == "BALANCED" else scarcity), -v["fill_pct"],
                    v["latency_ms"], name)
            candidates.append((rank,px,level["qty"],v))
        if not inside:
            skipped[name] = "Outside limit or empty"
    remaining = cmd["qty"]
    allocations = {}
    for rank, px, size, v in sorted(candidates, key=lambda c:c[0]):
        name = v["venue"]
        if not remaining:
            if name not in allocations:
                skipped[name] = "Lower ranked"
            continue
        take = min(size, remaining)
        leg = allocations.setdefault(name, dict(venue=name, qty=0, value=0, levels=[], seq=v["seq"],
                                      latency_ms=v["latency_ms"], fill_pct=v["fill_pct"],
                                      fee_ppm=v["fee_ppm"], tick=v["tick"]))
        leg["levels"].append(dict(price=px, qty=take, score=rank[1]))
        leg["qty"] += take
        leg["value"] += px*take
        remaining -= take
    legs = list(allocations.values())
    for leg in legs:
        leg["fee"] = fee(leg["value"], leg["fee_ppm"])
    total = sum(l["value"] for l in legs)
    fees = sum(l["fee"] for l in legs)
    return dict(legs=legs, skipped=skipped, routed=cmd["qty"]-remaining, remainder=remaining,
                gross=total, fees=fees, net=total+sign*fees, policy=policy,
                mid2=consolidated(venues)["mid2"],
                observations=[{k:v[k] for k in ("venue","status","seq","at","age_ms")} for v in venues])


def after(now, ms):
    return (datetime.fromisoformat(now)+timedelta(milliseconds=ms)).isoformat()


def allocate(p, decision, now):
    legs = list(p["legs"])
    if decision["routed"] > p["qty"]-p["filled"] or any(
            r["state"] in ("PENDING","UNCONFIRMED") for r in legs):
        raise ValueError("Outstanding routing commitments conflict with this allocation.")
    attempt = len(p["decisions"])+1
    for leg in decision["legs"]:
        legs.append(dict(leg, attempt=attempt, slot=len(legs)+1, state="PENDING", filled=0,
                         due=after(now, leg["latency_ms"]), order_id=None))
    p.update(legs=legs, decisions=p["decisions"]+[dict(decision, at=now)], updated=now)


def leg_for(p, slot):
    if type(slot) is not int or not 1 <= slot <= len(p["legs"]):
        raise ValueError("Unknown route leg.")
    return p["legs"][slot-1]


def change(p, slot, **fields):
    p["legs"] = [dict(r, **fields) if r["slot"] == slot else r for r in p["legs"]]


def prepare(p, cmd, child, now):
    leg = leg_for(p, cmd["slot"])
    if (leg["state"] != "PENDING" or leg["venue"] != cmd["venue_id"]
            or cmd["qty"] != leg["qty"] or datetime.fromisoformat(now) < datetime.fromisoformat(leg["due"])):
        raise ValueError("Route leg changed or is not due.")
    child.update(venue_id=leg["venue"], execution_id=f"{leg['venue']}-{p['id']}-{leg['slot']}")
    p["timeline"] = p["timeline"] + [dict(order_id=child["id"], slot=leg["slot"],
                      venue=leg["venue"], at=now, qty=leg["qty"], mid2=cmd["arrival2"])]
    p["index"] += 1


def posted(p, ticket, now, lost):
    slot = ticket["slot"]
    leg = leg_for(p, slot)
    change(p, slot, state="UNCONFIRMED" if lost else "CONFIRMED",
           order_id=ticket["id"], execution_id=ticket["execution_id"], filled=ticket["filled"],
           executed=ticket["value"], posted=now, venue_fee=fee(ticket["value"], leg["fee_ppm"]),
           confirm_at=after(now, 3000) if lost else None)


def needs_work(p):
    return p.get("venue") == "route" and (p["status"] in LIVE or
            any(l["state"] == "UNCONFIRMED" for l in p["legs"]))
