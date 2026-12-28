"""Offline walkthrough derived solely from the fictional paper seed."""
from edgedesk.settlement import charges, posttrade
from edgedesk.trading import oms_core, paper_seed, execution_quality, parent_costs, slicing, routing
from edgedesk.trading.matching import OrderBook


def example():
    symbol = "RELIANCE"
    genesis = paper_seed.opening()
    start = "2025-02-14T10:00:00+05:30"
    state = paper_seed.initialize(genesis, start)
    anchor = genesis["quotes"][symbol]
    book = OrderBook(anchor)
    book.replenish(0)
    tape, frames = [], []
    events = [dict(revision=0, at=start, command=genesis)]
    postings = [dict(p, revision=0, account="demo") for p in state["journal"]]
    for seq in range(1, 13):
        at = f"2025-02-14T10:00:{seq:02d}+05:30"
        book.replenish(seq)
        side = "SELL" if seq % 2 else "BUY"
        key = None
        if seq in (2, 5, 8, 11):
            cmd = dict(action="exchange", symbol=symbol, market=book.external(), side=side,
                       qty=8 if side=="BUY" else 4, kind="MARKET", tif="IOC")
            offset = len(state["journal"])
            receipt = oms_core.apply(state, cmd, at)
            events.append(dict(revision=len(events), at=at, command=cmd, receipt=receipt, accepted=True))
            postings.extend(dict(p, revision=len(events)-1, account="demo") for p in state["journal"][offset:])
            prints = receipt["trades"]
            key = receipt["order_id"]
            book = OrderBook.restore(state["depth"][symbol], [])
        else:
            _, _, prints = book.submit(side, 1+seq%4)
        rows = [dict(t, at=at, side=side) for t in prints]
        tape = (rows[::-1]+tape)[:16]
        frames.append(dict(seq=seq, kind="ORDER" if key else "FLOW", at=at, order_id=key,
                           revision=len(events)-1, bids=book.depth("BUY"), asks=book.depth("SELL"),
                           tape=tape, prints=rows, orders=[], anchor=anchor))
    paper = posttrade.replay(dict(snapshot=state,revision=len(events)-1),events,postings,oms_core.apply)
    quality = execution_quality.report(paper, events, symbol, charges.presets()["delivery"], 0, {})
    return dict(algorithms=algorithms(symbol, anchor), routing=route_example(symbol, anchor),
                quality=dict(quality, symbols=[symbol], as_of=frames[-1]["at"]),
                history=dict(symbol=symbol, symbols=[symbol], head=len(frames), frames=frames,
                             snapshots=[], snapshot_count=0, timeline=frames[::-1], stats={}, startup=None))


def algorithms(symbol, anchor):
    """A single isolated comparison also supplies the initial read-only schedule."""
    book = OrderBook(anchor)
    book.replenish(0)
    weights, label = slicing.profile([], 4)
    cmd = dict(symbol=symbol, side="BUY", qty=8, slots=4, interval=5, strategy="TWAP",
               price=anchor+50, kind="LIMIT", participation=20, clip=2)
    comparison = parent_costs.benchmark(cmd, book.external(), weights, label,
                                        charges.presets()["delivery"], 0, "2025-02-14", "RISE")
    p = dict(comparison["results"][1], id=1, paused=False, due=None, reason="")
    p["timeline"] = [dict(r, at=f"2025-02-14T10:00:{r['elapsed']:02d}+05:30")
                     for r in p["timeline"]]
    return dict(symbol=symbol, symbols=[symbol], anchor=anchor, parents=[p], benchmark=comparison,
                settings_version=0, shares=p["filled"], available=10_000_000-p["value"])


def route_example(symbol, anchor):
    """Use real paper matching for the frozen multi-venue walkthrough."""
    at = "2025-02-14T10:00:00+05:30"
    state = paper_seed.initialize(paper_seed.opening(), at)
    markets = {v:routing.ladder(anchor,v).external() for v in routing.VENUES}
    venues = [routing.quote(v,m,0,"OPEN",at,at) for v,m in markets.items()]
    cmd = dict(symbol=symbol, side="BUY", qty=12, price=anchor+50, policy="COST", kind="LIMIT")
    decision = routing.plan(cmd, venues)
    oms_core.apply(state, dict(cmd, action="route", op="start", decision=decision), at)
    history = {}
    for leg in sorted(state["orders"][0]["legs"], key=lambda l:l["due"]):
        v = leg["venue"]
        market = markets[v]
        child = dict(action="exchange", symbol=symbol, side="BUY", qty=leg["qty"], venue_id=v,
                     parent_id=1, slot=leg["slot"], kind="LIMIT", tif="IOC", price=cmd["price"],
                     market=market, arrival2=slicing.midpoint2(market))
        receipt = oms_core.apply(state, child, leg["due"])
        book = OrderBook.restore(state["depth"][routing.stream(symbol,v)], [])
        history[v] = dict(seq=1, kind="ORDER", at=leg["due"], prints=receipt["trades"],
                          order_id=receipt["order_id"], bids=book.depth("BUY"), asks=book.depth("SELL"))
    view = oms_core.view(state)
    return dict(symbols=[symbol], history=history, preview=dict(decision,accepted=True),
                frame=dict(symbol=symbol, anchor=anchor, venues=venues, book=routing.consolidated(venues),
                           routes=[view["orders"][-1]], revision=1+len(history), at=at, halted=False,
                           available=view["summary"]["available"], shares=12, max_order=2_500_000))
