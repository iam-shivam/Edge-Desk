"""Read-only transaction cost analysis of depth orders in a paper account.

Money inputs are integer paise. A doubled midpoint preserves the half-paisa
between adjacent ticks until final presentation. Positive signed cost is adverse.
"""
from collections import defaultdict
from datetime import datetime

from edgedesk.settlement import charges
from edgedesk.trading import oms_core


def _bps(cost2, base2):
    return round(10000 * cost2 / base2, 4) if base2 else None


def _arrival(market):
    # Independent liquidity only. The account's own displayed limit must not
    # improve its execution benchmark.
    bids = [p for _, side, p, _ in market["lots"] if side == "BUY"]
    asks = [p for _, side, p, _ in market["lots"] if side == "SELL"]
    return max(bids, default=None), min(asks, default=None)


def ticket(order, fills, bid, ask, mark, replaced=False):
    sign = 1 if order["side"] == "BUY" else -1
    qty = sum(f["qty"] for f in fills)
    gross = sum(f["amount"] for f in fills)
    if qty != order["filled"] or gross != order["value"]:
        raise ValueError("Execution totals differ from the paper order.")
    fee = sum(f["fee"] for f in fills)
    mid2 = bid+ask if bid and ask else None
    filled_cost2 = sign*(2*gross-mid2*qty) if mid2 else None
    open_order = order["status"] in oms_core.PENDING
    left = order["qty"]-qty
    # An amendment starts another ticket. Do not charge the original ticket
    # for missed shares that may still execute on the replacement.
    eligible = bool(mid2) and not open_order and (not left or mark is not None or replaced)
    missed2 = (sign*(2*mark-mid2)*left if eligible and left and not replaced else 0)
    shortfall2 = filled_cost2 + missed2 + 2*fee if eligible else None
    slippage = _bps(filled_cost2, mid2*qty) if qty and mid2 else None
    first_ms = None
    if fills:
        delay = datetime.fromisoformat(fills[0]["at"]) - datetime.fromisoformat(order["at"])
        first_ms = round(delay.total_seconds()*1000, 3)
    return dict(id=order["id"], symbol=order["symbol"], side=order["side"], kind=order["kind"],
                tif=order["tif"], at=order["at"], status=order["status"], replaces=order.get("replaces"),
                qty=order["qty"], filled=qty, value=gross, fees=fee, mid2=mid2, bid=bid, ask=ask,
                execution_cost2=filled_cost2, opportunity2=missed2 if eligible else None,
                mark=mark, shortfall2=shortfall2, replaced=replaced,
                slippage_bps=slippage, effective_spread_bps=_bps(filled_cost2*2, mid2*qty)
                if mid2 and qty else None, vwap=gross/qty if qty else None,
                fill_pct=round(qty*100/order["qty"], 2), first_ms=first_ms, fills=fills)


def totals(rows):
    filled = sum(r["filled"] for r in rows)
    qty = sum(r["qty"] for r in rows)
    covered = [r for r in rows if r["mid2"] and r["filled"]]
    final = [r for r in rows if r["shortfall2"] is not None]
    value = sum(r["value"] for r in rows)
    return dict(orders=len(rows), filled=filled, requested=qty, value=value,
                covered=len(covered), closed=len(final),
                vwap=value/filled if filled else None,
                fill_pct=round(filled*100/qty, 2) if qty else None,
                slippage_bps=_bps(sum(r["execution_cost2"] for r in covered),
                                  sum(r["mid2"]*r["filled"] for r in covered)),
                fees=sum(r["fees"] for r in rows),
                shortfall2=sum(r["shortfall2"] for r in final) if final else None,
                execution_cost2=sum(r["execution_cost2"] for r in final) if final else None,
                opportunity2=sum(r["opportunity2"] for r in final) if final else None,
                closed_fees=sum(r["fees"] for r in final))


def allocations(paper, events, rates):
    """Scope after allocating fees across *all* fills on each trading day."""
    if not paper["audit"]["ok"]:
        raise ValueError("Resolve paper reconciliation errors before measuring executions.")
    by_date, by_order = defaultdict(list), defaultdict(list)
    for fill in paper["fills"]:
        by_date[fill["trade_date"]].append(fill)
    for day in by_date.values():
        lines = charges.calculate(day, rates)["lines"]
        for f, line in zip(day, lines, strict=True):
            by_order[f["order_id"]].append(dict(id=f["id"], qty=f["qty"], price=f["price"],
                amount=f["amount"], at=events[f["revision"]]["at"], revision=f["revision"],
                fee=line["total"], components={k:line[k] for k in charges.COMPONENTS}))
    return by_order


def report(paper, events, symbol, rates, version, terminal_marks, side=None):
    by_order = allocations(paper, events, rates)
    arrivals = {}
    rejected = 0
    for ev in events:
        cmd = ev["command"]
        if (cmd["action"] != "exchange" or cmd["symbol"] != symbol or cmd.get("flow")
                or side and cmd["side"] != side):
            continue
        if not ev["accepted"]:
            rejected += 1
            continue
        key = ev["receipt"]["order_id"]
        arrivals[key] = _arrival(cmd["market"])
    orders = [o for o in paper["view"]["orders"] if o["id"] in arrivals]
    replaced = {o["replaces"] for o in orders if o.get("replaces")}
    rows = []
    for order in orders:
        key = order["id"]
        row = ticket(order, by_order[key], *arrivals[key], terminal_marks.get(key), key in replaced)
        if "parent_id" in order:
            row.update(parent_id=order["parent_id"], slot=order["slot"])
        if order.get("venue_id"):
            row.update(venue_id=order["venue_id"], execution_id=order["execution_id"])
        rows.append(row)
    return dict(symbol=symbol, side=side, revision=paper["revision"], rejected=rejected,
                settings_version=version, summary=totals(rows), rows=rows,
                by_side={s:totals([r for r in rows if r["side"] == s]) for s in ("BUY","SELL")})
