"""Synthetic depth response. Paise, shares and venue refreshes, never wall time.

Only executed customer flow adds pressure. The whole market shares a slow
component, so independent local widening cannot cross the composite book.
"""
from math import isqrt

from edgedesk.trading.matching import OrderBook


def pending(state, side, qty):
    result = dict(state)
    if qty:
        result[side] = state.get(side, 0) + qty
    return result


def decay(value, percent):
    return (1 if value >= 0 else -1) * (abs(value) * percent // 100)


def evolve(state, net, retention=65):
    """One tick. Fast book pressure decays separately from the common shift."""
    buy, sell = state.get("BUY", 0), state.get("SELL", 0)
    slow = decay(state.get("slow", 0), 92) + net
    fast = decay(state.get("fast", 0), retention) + buy - sell
    return dict(slow=max(-400, min(400, slow)), fast=max(-400, min(400, fast)),
                asks=min(60, decay(state.get("asks", 0) + buy, retention)),
                bids=min(60, decay(state.get("bids", 0) + sell, retention)))


def shift(state):
    x = state.get("slow", 0)
    return (1 if x >= 0 else -1) * isqrt(abs(x) * 4)


def reshape(book, state, tick, *, move=0, size_pct=100, widen=0):
    """Reprice external makers outwards on tick. Deplete from the touch first."""
    data = book.external()
    remaining = {s: state.get(s, 0) for s in ("asks", "bids")}
    lots = []
    for priority, side, px, qty in data["lots"]:
        sign, key = (1, "asks") if side == "SELL" else (-1, "bids")
        pressure = max(0, sign * state.get("fast", 0))
        px += move + shift(state) + sign * (widen + isqrt(pressure * 4))
        px += (-px) % tick if sign > 0 else -(px % tick)
        size = qty * size_pct // 100
        used = min(remaining[key], size)
        remaining[key] -= used
        if size > used and 0 < px <= 100_000_000:
            lots.append([priority, side, px, size - used])
    return OrderBook.restore(dict(data, lots=lots), [])


def metrics(book):
    bids, asks = book["bids"], book["asks"]
    bid = sum(l["qty"] for l in bids)
    ask = sum(l["qty"] for l in asks)
    mid = (bids[0]["price"] + asks[0]["price"]) / 2 if bids and asks else None
    spread = asks[0]["price"] - bids[0]["price"] if mid else None

    def near(levels):
        if not levels or not mid:
            return 0
        return sum(l["qty"] for l in levels if abs(l["price"] - mid) * 10000 <= 2 * mid)

    return dict(bid_qty=bid, ask_qty=ask, bid_near=near(bids), ask_near=near(asks),
                imbalance=round(100 * (bid - ask) / (bid + ask), 1) if bid + ask else None,
                spread_bp=round(spread * 10000 / mid, 3) if mid else None)


def penalty(venue, side, qty):
    """Per-share scarcity penalty, in millionths of a paisa like routing.plan."""
    key = "asks" if side == "BUY" else "bids"
    depth = sum(level["qty"] for level in venue[key][:3])
    pressure = venue.get("impact", {}).get(key, 0)
    return 1_000_000 * min(80, (qty + 2 * pressure) * 10 // max(1, depth))


def estimate(plan, side):
    """Decompose arrival cost. The projected next-tick shift is informational."""
    qty, mid2 = plan["routed"], plan["mid2"]
    sign = 1 if side == "BUY" else -1
    cost2 = (2 * plan["net"] - mid2 * qty) * sign if mid2 and qty else None
    return dict(fill_pct=round(100 * qty / (qty + plan["remainder"]), 2),
                arrival_bp=round(cost2 * 10000 / (mid2 * qty), 3) if cost2 is not None else None,
                shift_paise=sign * isqrt(4 * min(qty, 400)),
                levels=sum(len(leg["levels"]) for leg in plan["legs"]))
