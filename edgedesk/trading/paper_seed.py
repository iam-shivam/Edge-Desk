"""Fictional inputs for the local simulator and offline dashboard sample."""
from decimal import Decimal, ROUND_HALF_UP
from edgedesk.market.research import SYMS, demo
from edgedesk.trading import oms_core


def paise(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def opening(simulated=True, cash=10_000_000):
    quotes = {s: paise(list(demo(s))[-1][4]) for s in SYMS} if simulated else {}
    return dict(action="open", cash=cash, quotes=quotes)


def initialize(command, at):
    account = oms_core.new_account(command["cash"])
    account["journal"][0]["at"] = at
    oms_core.roll_day(account, at)
    for symbol, price in command["quotes"].items():
        oms_core.apply(account, dict(action="tick", symbol=symbol, price=price, volume=1000), at)
    return account


def example():
    """Create a static example with no connection to the user's paper account."""
    at = "2025-02-14T15:30:00+05:30"
    start = opening()
    state = initialize(start, at)
    price = start["quotes"]["RELIANCE"]
    for op in (
        dict(action="order", symbol="RELIANCE", side="BUY", kind="MARKET", qty=4),
        dict(action="tick", symbol="RELIANCE", price=price+1250, volume=150),
        dict(action="order", symbol="RELIANCE", side="SELL", kind="LIMIT", qty=2, price=price+4000),
        dict(action="order", symbol="INFY", side="BUY", kind="LIMIT", qty=3,
             price=start["quotes"]["INFY"]-2500),
    ):
        oms_core.apply(state, op, at)
    return dict(mode="paper", feed="simulated", storage="sample", as_of=at,
                revision=4, account=oms_core.view(state))
