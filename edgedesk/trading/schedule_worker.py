"""Schedule paper IOC slices in the same transaction as the triggering depth tick."""
from datetime import datetime

from sqlalchemy import select

from edgedesk.trading import slicing
from edgedesk.trading.exchange_journal import check_event


def running(row, symbol):
    return [p for p in slicing.active(row["snapshot"]["orders"], symbol) if not p["paused"]]


def _volumes(db, journal, symbol, after, limit=None):
    events = journal.events
    query = select(events).where(journal.scope(events, symbol), events.c.seq > after,
                                 events.c.kind.in_(("FLOW", "MATCH")))
    query = query.order_by(events.c.seq.desc()).limit(limit) if limit else query.order_by(events.c.seq)
    for event in db.execute(query).mappings():
        check_event(event)
        yield sum(t["qty"] for t in event["body"]["prints"] if t["order_id"] is None)


def profile(db, journal, symbol, slots):
    volumes = list(_volumes(db, journal, symbol, 0, 4*slots))
    return slicing.profile(volumes[::-1], slots)


def dispatch(store, db, row, symbol, cursor):
    """Advance at most once per parent per tick, even after downtime.

    A slot, child, cash entries, journal updates and outbox commit together.
    The SQL account lock serializes competing workers. Re-read each parent
    because a preceding fill can trip the account's loss latch.
    """
    for original in running(row, symbol):
        key = original["id"]
        p = row["snapshot"]["orders"][key-1]
        if not p["due"] or store.clock() < datetime.fromisoformat(p["due"]):
            continue
        market = cursor.state["market"]
        volume = p["volume"] + sum(_volumes(db, store.depth, symbol, p["seq"]))
        _, qty = slicing.decision(p, market, volume)
        slot = p["index"] + 1
        intent = f"slice:{key}:{slot}"
        cmd = dict(parent_id=key, slot=slot, qty=qty, symbol=symbol, volume=volume, seq=cursor.seq)
        if qty:
            cmd.update(action="exchange", price=p["price"], side=p["side"], kind="LIMIT", tif="IOC")
        else:
            cmd.update(action="algo", op="wait")
        result = store.submit_in(db, intent, cmd, market=market)
        if not result["accepted"]:
            # A permanent rejection (e.g. self-cross) must not retry forever.
            cancel = store.submit_in(db, intent+":stop", dict(action="algo", op="cancel",
                                      parent_id=key, reason=result["receipt"]["message"]))
            if not cancel["accepted"]:
                raise ValueError("Failed to release the parent after a child rejection.")
        row = store._row(db, False)
        cursor = store.depth.current(db, symbol, row["snapshot"])
    return row, cursor
