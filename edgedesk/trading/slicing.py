"""Deterministic paper schedules. No broker adapter, wall clock or database."""
from datetime import datetime, timedelta

STRATEGIES = ("TWAP", "VWAP", "POV", "ICEBERG", "ADAPTIVE")


def midpoint2(market):
    bid = max((p for _, side, p, _ in market["lots"] if side == "BUY"), default=None)
    ask = min((p for _, side, p, _ in market["lots"] if side == "SELL"), default=None)
    return bid + ask if bid and ask else None


def profile(volumes, slots):
    """Bin a preceding window of external market prints, never future fills."""
    if len(volumes) >= slots and sum(volumes):
        weights = [0] * slots
        for i, volume in enumerate(volumes):
            weights[i * slots // len(volumes)] += volume
        return weights, "Prior simulated flow"
    # Explicit, symmetric opening/closing volume assumption for a new book.
    return [1 + abs(2*i + 1 - slots) for i in range(slots)], "Synthetic U-curve"


def next_due(now, seconds):
    return (datetime.fromisoformat(now) + timedelta(seconds=seconds)).isoformat()


def validate(cmd):
    if cmd["strategy"] not in STRATEGIES or cmd["kind"] != "LIMIT":
        raise ValueError("Choose a supported schedule with a protective limit.")
    for field, minimum, maximum in (("slots", 2, 60), ("interval", 1, 3600),
                                    ("participation", 1, 100), ("clip", 1, 1_000_000)):
        if type(cmd[field]) is not int or not minimum <= cmd[field] <= maximum:
            raise ValueError(f"Invalid {field}.")
    if cmd["strategy"] == "ICEBERG" and cmd["clip"] * cmd["slots"] < cmd["qty"]:
        raise ValueError("Increase the clip or number of intervals to cover the parent.")


def decision(parent, market, volume):
    """Cumulative target and IOC size. Unfilled shares stay with the parent."""
    qty, filled = parent["qty"], parent["filled"]
    slot, slots = parent["index"] + 1, parent["slots"]
    strategy = parent["strategy"]
    if strategy == "VWAP":
        weights = parent["weights"]
        target = qty * sum(weights[:slot]) // sum(weights)
    elif strategy == "POV":
        target = min(qty, volume * parent["participation"] // 100)
    elif strategy == "ICEBERG":
        target = min(qty, slot * parent["clip"])
    else:
        target = qty * slot // slots
    size = max(0, target - filled)
    if strategy == "ICEBERG":
        size = min(size, parent["clip"])
    if strategy == "ADAPTIVE" and slot < slots:
        # Only take the best external level, up to twice the normal clip.
        buy = parent["side"] == "BUY"
        contra = [(price, count) for _, side, price, count in market["lots"]
                  if side != parent["side"] and
                  (price <= parent["price"] if buy else price >= parent["price"])]
        best = (min if buy else max)((p for p, _ in contra), default=None)
        depth = sum(q for p, q in contra if p == best)
        size = min(depth, qty-filled, 2*((qty+slots-1)//slots))
    return target, size


def progress(parent, cmd, now, child=None):
    target, size = decision(parent, cmd["market"], cmd["volume"])
    if (cmd["slot"] != parent["index"]+1 or cmd["volume"] < parent["volume"]
            or cmd["seq"] < parent["seq"] or cmd["qty"] != size
            or bool(size) != bool(child) or parent["paused"]
            or datetime.fromisoformat(now) < datetime.fromisoformat(parent["due"])):
        raise ValueError("Schedule changed or is not due.")
    row = dict(slot=cmd["slot"], target=target, qty=size, at=now, volume=cmd["volume"],
               order_id=child["id"] if child else None, mid2=midpoint2(cmd["market"]))
    parent.update(index=cmd["slot"], volume=cmd["volume"], seq=cmd["seq"], updated=now,
                  due=next_due(now, parent["interval"]), timeline=parent["timeline"] + [row])


def active(orders, symbol=None):
    return [o for o in orders if o.get("venue") == "algo" and o["status"] in ("OPEN","PARTIAL")
            and (symbol is None or o["symbol"] == symbol)]
