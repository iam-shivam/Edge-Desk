"""Execution amendments for the long-only simulated FIX exchange. Integer paise only."""
from copy import deepcopy

from edgedesk.trading import oms_core as oms

REASONS = {"Price error", "Quantity error", "Booking error", "Duplicate fill", "Venue reversal"}


def active(records):
    """Index the surviving versions in original trade order, even after late corrections."""
    roots, heads = {}, {}
    for key in sorted(records):
        record = records[key]
        event = record.get("event", "F")
        if event == "F":
            root = key
        else:
            root = roots.pop(record["ref"], None)
            if root is None:
                raise ValueError("Missing or superseded execution reference.")
            if event == "H":
                del heads[root]
                continue
        roots[key] = root
        heads[root] = key
    return heads


def original_tickets(state, matches, by_ticket):
    """Resolve executions saved before the introduction of per-fill ticket IDs."""
    result = {}
    for last, logical in by_ticket.items():
        chain = []
        while last:
            physical = state["orders"][last-1]
            chain.append([last, physical["filled"]])
            last = physical.get("replaces")
        for key in sorted(matches):
            row = matches[key]
            if row["order"] != logical["id"]:
                continue
            while chain and not chain[-1][1]:
                chain.pop()
            if not chain or chain[-1][1] < row["qty"]:
                raise ValueError("Fill and order history differ.")
            result[key] = chain[-1][0]
            chain[-1][1] -= row["qty"]
    return result


def inventory(records):
    """Replay weighted average cost in fill order, including sales after a corrected buy."""
    positions = {}
    realized = 0
    for key in active(records).values():
        r = records[key]
        sym, qty, value = r["symbol"], r["qty"], r["price"] * r["qty"]
        p = positions.setdefault(sym, dict(qty=0, cost=0))
        if r["side"] == "1":
            p["qty"] += qty
            p["cost"] += value
        else:
            if qty > p["qty"]:
                raise ValueError("A later sale would create a short position.")
            cost = oms._allocate(p["cost"], qty, p["qty"])
            realized += value-cost
            p["qty"] -= qty
            p["cost"] -= cost
            if not p["qty"]:
                del positions[sym]
    return positions, realized


def post_delta(state, now, order, memo, account, delta):
    if delta:
        debit, credit = (account, oms.FREE) if delta > 0 else (oms.FREE, account)
        oms._post(state, now, order, memo, debit, credit, abs(delta))


def amend(broker, event, ref, qty, price, reason, now):
    """Validate and revalue a private copy before publishing any change to the broker."""
    if event not in ("G", "H") or reason not in REASONS:
        raise ValueError("Choose an adjustment type and a valid reason.")
    heads = active(broker.matches)
    root = next((k for k, v in heads.items() if v == ref), None)
    if not root:
        raise ValueError("Choose the latest active execution. This reference is stale or unknown.")
    old = broker.matches[ref]
    state = deepcopy(broker.state)
    oms.roll_day(state, now)
    physical = state["orders"][broker.origins[root]-1]
    item = next(i for i in broker.by_ticket.values() if i["id"] == old["order"])
    current = state["orders"][item["ticket"]-1]
    if event == "H":
        qty, price = 0, old["price"]
    elif qty == old["qty"] and price == old["price"]:
        raise ValueError("Change the price or quantity before correcting a fill.")
    elif (physical["kind"] == "LIMIT" and
          (price > physical["price"] if old["side"] == "1" else price < physical["price"])):
        raise ValueError("Corrected price is outside the original order limit.")
    delta = qty-old["qty"]
    value_delta = price*qty-old["qty"]*old["price"]
    filled = item["filled"]+delta
    if not 0 <= filled <= item["qty"] or not 0 <= physical["filled"]+delta <= physical["qty"]:
        raise ValueError("Adjusted quantity would exceed the original order.")
    if item["value"]+value_delta > state["limits"]["max_order"]:
        raise ValueError("Adjustment exceeds the per-order limit.")
    # Never add liquidity back to a book whose queue may have changed.
    if delta and current["status"] in oms.PENDING:
        oms._cancel(state, current, now, "Remainder withdrawn after quantity change")
    physical.update(filled=physical["filled"]+delta, value=physical["value"]+value_delta, updated=now)
    if physical["filled"] == physical["qty"]:
        physical.update(status="FILLED", reason="")
    elif physical["status"] == "FILLED":
        physical.update(status="CANCELLED", reason="Execution reduced after fill")
    execution = f"E{broker.serial+1:06d}"
    record = dict(old, event=event, ref=ref, qty=qty if event=="G" else old["qty"],
                  price=price, cumulative=filled, reason=reason)
    records = {**broker.matches, execution:record}
    positions, realized = inventory(records)
    before = oms.view(state)["summary"]
    cost = sum(p["cost"] for p in positions.values())
    memo = f"{'Correct' if event=='G' else 'Bust'} {ref} / {execution}"
    post_delta(state, now, physical, memo, oms.STOCK, cost-before["cost"])
    post_delta(state, now, physical, memo, oms.PNL, before["realized"]-realized)
    state["positions"] = positions
    if oms._balances(state)[oms.FREE] < 0:
        raise ValueError("Insufficient available cash for this adjustment.")
    if any(oms._shares_held(state, sym) > positions.get(sym, {}).get("qty",0) for sym in state["quotes"]):
        raise ValueError("Cancel working sell orders that reserve the affected shares first.")
    oms._enforce(state, now)
    if not oms.view(state)["integrity"]["ok"]:
        raise ValueError("Adjustment would leave the ledger inconsistent.")
    broker.state = state
    broker.serial += 1
    broker.matches[execution] = record
    item.update(filled=filled, value=item["value"]+value_delta)
    item["status"] = ("FILLED" if filled == item["qty"] else
                      "PARTIAL" if current["status"] in oms.PENDING and filled else
                      "OPEN" if current["status"] in oms.PENDING else "CANCELLED")
    kind, tags = broker.report(item, event, trade=record, reason=reason, execution=execution)
    tags[19] = ref
    return [(kind, tags), *broker.cancellations()]
