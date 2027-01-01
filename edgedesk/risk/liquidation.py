"""Deterministic next action for a single margin call in the paper simulator."""
from fractions import Fraction

INTERVAL = 5
# Relative execution costs and tie-break priority, all fictional.
LIQUIDITY = {"INFY": 1, "RELIANCE": 2, "TCS": 3}


def first_cover(limit, quote, unit_cost):
    """Find the smallest covering quantity within a clip, or None.

    Without open buys, the requirement cannot increase as one holding shrinks.
    For [lo, hi] the best possible free margin uses the requirement at hi and
    the fee at lo. Prune that interval only if even this bound is negative.
    This also handles penny rounding where net proceeds are not monotonic.
    """
    def search(lo, hi):
        if quote(hi)["available"] + (hi-lo)*unit_cost < 0:
            return None
        if lo == hi:
            return lo
        mid = (lo+hi)//2
        return search(lo, mid) or search(mid+1, hi)

    return search(1, limit)


def choose(state, before, project):
    """Cancel reservations first. Otherwise compare one bounded sale per name."""
    if state["orders"]:
        o = min(state["orders"].values(), key=lambda row: row["id"])
        return dict(kind="cancel", symbol=o["symbol"], qty=o["remaining"], order=o["id"], cost=0)
    config = state["controls"]
    choices = []
    for symbol, position in state["positions"].items():
        mark = state["marks"][symbol]
        limit = min(position["qty"], config["clip"])
        priority = LIQUIDITY[symbol]
        # Round down per share so a zero-cost run matches a manual close.
        fee = mark * config["cost_bp"] * priority // 10000
        cache = {}

        def quote(qty):
            if qty not in cache:
                cache[qty] = project(symbol, qty, qty*fee)
            return cache[qty]

        covering = first_cover(limit, quote, fee)
        qty = covering or limit
        after = quote(qty)
        improvement = after["available"]-before["available"]
        cost = qty*fee
        # Prefer a cure, then lower cost per paise freed. Liquidity breaks ties.
        rank = (covering is None, improvement <= 0, Fraction(cost, max(1, improvement)),
                priority, -improvement, symbol)
        decision = dict(kind="sell", symbol=symbol, qty=qty, price=mark, cost=cost,
                        available=after["available"], relief=improvement, covers=bool(covering))
        choices.append((rank, decision))
    return min(choices)[1] if choices else None
