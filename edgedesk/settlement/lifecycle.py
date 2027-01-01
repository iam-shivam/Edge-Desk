"""Version 1 of the simulated trade lifecycle. No network or database dependencies."""
from copy import deepcopy

from edgedesk.risk import margin_engine as margin
from edgedesk.settlement.clearing import OPENING, Inconsistent, add, amount, opposite
from edgedesk.trading import fix_lifecycle, oms_core
from edgedesk.trading.fix_broker import MARKS


def empty():
    return dict(orders={}, marks=dict(MARKS), records={}, roots={}, batches={}, settled={},
                traded={}, outstanding={}, journal_revision=0, seen_broker=False)


def broker_snapshot(broker):
    fields = ("id", "client", "symbol", "side", "qty", "filled", "status", "price")
    return dict(orders={order["id"]: {f: order[f] for f in fields}
                        for order in broker.by_ticket.values()}, marks=dict(broker.marks))


def event_for(row):
    """Only the financial facts cross the boundary. No credentials or browser tokens."""
    e, receipt = row["event"], row["receipt"]
    topic = {"F":"fill", "G":"correction", "H":"bust"}.get(e.get("event"), e["action"])
    return dict(version=1, kind=topic, data=dict(revision=row["revision"], command=e, result=receipt))


def require(ok):
    if not ok:
        raise Inconsistent("Invalid lifecycle event or financial balance.")


def consume(state, event):
    """Fold a single envelope into a detached state and return the timeline entry."""
    require(event["version"] == 1)
    kind, data = event["kind"], event["data"]
    entry = dict(kind=kind, orders=[], movement={})
    if kind == "broker":
        orders, marks = data["orders"], data["marks"]
        require(set(marks) == set(MARKS) and all(type(v) is int and v > 0 for v in marks.values()))
        require(set(state["orders"]) <= set(orders))
        changed = [o for k, o in orders.items() if state["orders"].get(k) != o]
        entry.update(orders=sorted(o["id"] for o in changed),
                     label=", ".join(f"{o['id']} · {o['status']}" for o in sorted(changed, key=lambda o:o["id"]))
                     or "Paper marks updated")
        state.update(orders=orders, marks=marks, seen_broker=True)
        return entry

    e, receipt = data["command"], data["result"]
    require(data["revision"] == state["journal_revision"]+1)
    state["journal_revision"] += 1
    records = state["records"]
    if kind in ("fill", "correction", "bust"):
        key, ref = e["execution"], e["ref"]
        require(e["action"] == "execution" and key == receipt["execution"]
                and {"F":"fill","G":"correction","H":"bust"}[e["event"]] == kind
                and e["cursor"] == len(records)+1 and key not in records)
        previous = records.get(ref)
        if kind == "fill":
            require(not ref)
        else:
            require(previous and previous["order"] == e["order"] and previous["symbol"] == e["symbol"]
                    and previous["side"] == e["side"])
        delta = add(amount(e), opposite(amount(previous)) if previous else {})
        require(delta == receipt["delta"])
        root = state["roots"][ref] if ref else key
        state["roots"][key] = root
        records[key] = e
        # A correction can change the cost basis of a later sale.
        fix_lifecycle.inventory(records)
        state["traded"] = add(state["traded"], delta)
        state["outstanding"] = add(state["outstanding"], delta)
        entry.update(label=f"{kind.title()} {key} · {e['symbol']}", orders=[e["order"]],
                     execution=key, root=root, reference=ref, movement=delta)
        return entry

    require(kind == e["action"])
    if kind == "calendar":
        entry.update(label="Settlement calendar updated")
        return entry
    number = str(receipt["batch"])
    if kind == "lock":
        require(number not in state["batches"])
        members = data["members"]
        require(len(members) == receipt["count"] and all(k in records for k in members))
        state["batches"][number] = dict(orders=sorted({records[k]["order"] for k in members}),
                                        roots=sorted({state["roots"][k] for k in members}),
                                        remaining=receipt["total"], status=receipt["status"])
    elif kind in ("deliver","fail"):
        batch = state["batches"][number]
        movement = receipt["desk"]
        require(not add(movement, receipt["house"]) and
                add(batch["remaining"], opposite(movement)) == receipt["remaining"])
        require(receipt["status"] != "FAILED" or not movement)
        state["settled"] = add(state["settled"], movement)
        state["outstanding"] = add(state["outstanding"], opposite(movement))
        batch.update(remaining=receipt["remaining"], status=receipt["status"])
        entry.update(movement=movement, reason=receipt["reason"])
    else:
        raise Inconsistent("Unsupported lifecycle topic.")
    entry.update(batch=int(number), orders=state["batches"][number]["orders"],
                 roots=state["batches"][number]["roots"],
                 label=f"Batch {number} · {receipt['status']}")
    return entry


def identify(epoch, seq, entry):
    """The root survives corrections. A net delivery may refer to several original trades."""
    roots = [entry["root"]] if "root" in entry else entry.get("roots", [])
    return dict(event_id=f"{epoch}/{seq}", trade_ids=[f"{epoch}/{root}" for root in roots], **entry)


def risk_view(state):
    """Isolated analytical margin on economic holdings. Delivery never creates additional exposure."""
    positions, realized = fix_lifecycle.inventory(state["records"])
    book = margin.new(0)
    book.update(capital=OPENING, positions=positions, realized=realized)
    book["marks"].update(state["marks"])
    book["controls"]["portfolio"] = True
    for key, order in state["orders"].items():
        if order["side"] == "1" and order["status"] in oms_core.PENDING:
            book["orders"][key] = dict(symbol=order["symbol"], remaining=order["qty"]-order["filled"])
    risk = margin.mark_to_market(book)
    require(add(state["settled"], state["outstanding"]) == state["traded"])
    require(add({symbol: pos["qty"] for symbol, pos in positions.items()},
                {"INR":risk["equity"]-OPENING-risk["market"]}) == state["traded"])
    return dict(positions=positions, marks=state["marks"], orders=state["orders"],
                traded=state["traded"], settled=state["settled"], outstanding=state["outstanding"],
                settled_cash=OPENING+state["settled"].get("INR",0),
                risk={k:risk[k] for k in ("market","exposure","realized","unrealized","equity",
                                         "initial","maintenance","available","reserved","shortfall")})


def example():
    from edgedesk.settlement.clearing import Clearing
    b = Clearing()
    state = empty()
    timeline = []
    def add_example(event):
        timeline.append(dict(seq=len(timeline)+1, version=1, created="2026-12-18T04:30:00+00:00",
                             **identify("demo2026", len(timeline)+1, consume(state, event))))
    order = dict(id="P000001", client="C00002", symbol="INFY", side="1", qty=40, filled=40,
                 price=10000, status="FILLED")
    add_example(dict(version=1, kind="broker", data=dict(orders={order["id"]:order}, marks=dict(MARKS))))
    for i, cmd in enumerate([
        dict(action="execution", cursor=1, execution="E000001", event="F", ref=None, symbol="INFY",
             order=order["id"], day="2026-12-18", side="1", qty=40, price=10000),
        dict(action="lock", due="2026-12-21"),
        dict(action="deliver", batch=1, day="2026-12-21", percent=50)
    ], 1):
        event = event_for(dict(revision=i, event=cmd, receipt=deepcopy(b.apply(cmd))))
        if cmd["action"] == "lock":
            event["data"]["members"] = b.batches[-1]["executions"]
        add_example(event)
    return dict(mode="paper", epoch="demo2026", archived=False, archives=[], version=8, timeline=timeline,
                tail=4, applied=4, ack=4, phase="CURRENT", fault="", attempts=0, error="", actions=[],
                checks={"Clearing":True, "FIX":True, "Inventory":True, "Checkpoint":True}, **risk_view(state))
