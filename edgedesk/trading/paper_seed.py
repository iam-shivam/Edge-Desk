"""Fictional inputs for the local simulator and offline dashboard sample."""
from decimal import Decimal, ROUND_HALF_UP
from edgedesk.market.research import SYMS, demo
from edgedesk.trading import oms_core
from edgedesk.trading.matching import OrderBook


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


def depth_example():
    """A read-only offline depth sample from the same matching engine."""
    anchor = opening()["quotes"]["RELIANCE"]
    book = OrderBook(anchor)
    tape = []
    for step in range(8):
        book.replenish(step)
        side = "SELL" if step % 2 else "BUY"
        _, _, trades = book.submit(side, 1 + step * 7 % 12)
        for trade in trades:
            tape.insert(0, dict(trade, side=side, at=f"2025-02-14T15:29:5{step}+05:30"))
    return dict(symbol="RELIANCE", anchor=anchor, at=tape[0]["at"], bids=book.depth("BUY"),
                asks=book.depth("SELL"), tape=tape[:16], active=[], recent=[],
                available=10_000_000, reserved=0, shares=0, max_order=2_500_000)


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
