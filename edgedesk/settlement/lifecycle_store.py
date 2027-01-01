"""Read-only financial reconciliation and owner-scoped paper recovery commands."""
from copy import deepcopy
from datetime import datetime
from time import time

from sqlalchemy import select

from edgedesk.operations import interlock
from edgedesk.settlement import clearing_store, lifecycle as model, lifecycle_outbox as queue
from edgedesk.settlement.lifecycle_schema import heads, events, controls
from edgedesk.settlement.lifecycle_worker import save, verify_event
from edgedesk.trading import fix_store, oms_core
from edgedesk.trading.paper_store import Conflict, transaction


def inspect_stream(db, scope, h):
    """Verify the entire source, including the unapplied tail, before authorizing a rebuild."""
    state, prefix, rows = model.empty(), "", []
    checkpoint = deepcopy(state)
    stmt = select(events).filter_by(**scope).order_by(events.c.seq)
    for row in db.execute(stmt).mappings():
        seq = len(rows)+1
        verify_event(scope, prefix, row, seq)
        entry = model.consume(state, row["envelope"])
        rows.append(dict(seq=seq, created=row["created"], version=row["envelope"]["version"],
                         **model.identify(scope["epoch"], seq, entry)))
        prefix = row["digest"]
        if seq == h["applied"]:
            checkpoint = deepcopy(state)
    model.require(len(rows) == h["tail"] and prefix == h["source_hash"])
    saved_prefix = "" if not h["applied"] else db.scalar(select(events.c.digest).filter_by(
        **scope, seq=h["applied"]))
    valid = (checkpoint == h["state"] and saved_prefix == h["prefix"]
             and h["proof"] == queue.proof(scope, h))
    return state, checkpoint, rows, valid


def reconcile(db, scope, state, book):
    source = clearing_store.Stream(db, **scope)
    if book:
        source.capture(book.session)
    clearing = source.engine.report(datetime.now(oms_core.IST).date().isoformat())
    totals = model.risk_view(state)
    matches = (state["journal_revision"] == source.revision and state["settled"] == clearing["settled"]
               and state["traded"] == clearing["audit"]["effective"]
               and state["outstanding"] == clearing["outstanding"])
    for item in source.engine.executions:
        raw = state["records"].get(item["execution"])
        if not raw or any(item[k] != v for k,v in raw.items()):
            matches = False
    for b in clearing["batches"]:
        projected = state["batches"].get(str(b["id"]))
        if not projected or any(projected[k] != b[k] for k in ("status", "remaining")):
            matches = False
    checks = {"Clearing":matches, "FIX":None, "Inventory":True}
    if book:
        broker = book.session.broker
        expected = model.broker_snapshot(broker)
        checks["FIX"] = (not book.session.snapshot()["drop_copy"]["differences"]
                         and expected["marks"] == state["marks"] and expected["orders"] == state["orders"]
                         and broker.state["positions"] == totals["positions"]
                         and oms_core.view(broker.state)["summary"]["cash"] == model.OPENING +
                         state["traded"].get("INR",0))
    return checks


def phase(h, verified):
    if h["fault"] == "dead":
        return "DEAD_LETTER"
    if not verified:
        return "DRIFT"
    if h["fault"] == "paused":
        return "PAUSED"
    if h["attempts"]:
        return "RETRYING"
    if h["applied"] > h["ack"]:
        return "ACK_PENDING"
    if h["ack"] < h["tail"]:
        return "SYNCING"
    return "CURRENT" if h["tail"] else "EMPTY"


def control(db, scope, h, cmd, key, complete, verified, checkpoint_valid):
    prior = db.scalar(select(controls.c.command).filter_by(**scope, request_id=key))
    if prior:
        if prior != cmd:
            raise Conflict("Use a new key for a different recovery command.")
        return True
    if cmd["expected"] != h["version"]:
        raise Conflict("The stream changed. Refresh before confirming.")
    action = cmd["action"]
    if action != "rebuild" and not checkpoint_valid:
        raise Conflict("Rebuild the damaged checkpoint before starting or resuming delivery.")
    if action == "rebuild":
        if not verified:
            raise Conflict("Resolve source differences before rebuilding.")
        h.update(state=complete, applied=h["tail"], ack=h["tail"], prefix=h["source_hash"],
                 attempts=0, fault="", error="", wake=None)
        h["proof"] = queue.proof(scope, h)
    elif action == "resume":
        if not h["fault"] and not h["attempts"]:
            raise Conflict("There is no paused or failed delivery to resume.")
        h.update(attempts=0, fault="", error="", wake=int(time()) if h["ack"] < h["tail"] else None)
    elif action in ("interrupt", "reject"):
        if not verified or h["tail"] != h["ack"] or h["fault"]:
            raise Conflict("Wait for the current stream to finish before starting a drill.")
        h["fault"] = action
    else:
        raise ValueError("Unknown recovery command.")
    save(db, scope, h)
    db.execute(controls.insert().values(**scope, request_id=key, command=cmd, created=queue.now(),
                                        cursor=h["ack"], version=h["version"]))
    return False


def run(engine, account, owner, epoch=None, cmd=None, key=None):
    if account != "demo":
        raise Conflict("A demo account is required.")
    write = cmd is not None
    with transaction(engine, write) as db:
        if write:
            interlock.require_open(db, account)
        # Keep the same lock order as FIX producers. The consumer locks only its own stream.
        session = db.execute(select(fix_store.sessions).filter_by(account=account, owner=owner)
                             .with_for_update(read=not write)).mappings().first()
        book = fix_store.Book.load(db, (account,owner), session) if session else None
        current = book.epoch if book else None
        selected = epoch or current
        archives = [row[0] for row in db.execute(select(heads.c.epoch).filter_by(account=account, owner=owner)
                    .where(heads.c.epoch != current).order_by(heads.c.updated.desc()))]
        archived = selected != current
        if archived and selected not in archives:
            raise Conflict("Unknown session for this account.")
        scope = dict(account=account, owner=owner, epoch=selected)
        h = (queue.head(db, scope, create=write, lock=write) if selected else None) or queue.initial(scope)
        replayed, rows = False, []
        if selected:
            complete, projected, rows, valid = inspect_stream(db, scope, h)
            checks = reconcile(db, scope, complete, None if archived else book)
            if write:
                replayed = control(db, scope, h, cmd, key, complete, False not in checks.values(), valid)
                if cmd["action"] == "rebuild" and not replayed:
                    projected, valid = complete, True
        else:
            if write:
                raise Conflict("Open a FIX session first.")
            projected, valid, checks = h["state"], True, {}
        checks["Checkpoint"] = valid
        verified = False not in checks.values()
        history = select(controls).filter_by(**scope).order_by(controls.c.version.desc()).limit(20)
        actions = [dict(action=row["command"]["action"], created=row["created"],
                        cursor=row["cursor"], version=row["version"]) for row in db.execute(history).mappings()]
        return dict(mode="paper", epoch=selected, archived=archived, archives=archives, checks=checks,
                    version=h["version"], phase=phase(h, verified), applied=h["applied"], ack=h["ack"],
                    tail=h["tail"], fault=h["fault"], error=h["error"], attempts=h["attempts"],
                    replayed=replayed, actions=actions, timeline=rows, **model.risk_view(projected))
