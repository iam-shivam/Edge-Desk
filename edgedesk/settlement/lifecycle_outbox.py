"""Append inside the original FIX/clearing transaction. No separate network call."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from time import time

from sqlalchemy import select

from edgedesk.settlement import lifecycle as model
from edgedesk.settlement.lifecycle_schema import events, heads


def now():
    return datetime.now(timezone.utc).isoformat()


def checksum(*parts):
    return sha256(json.dumps(parts, sort_keys=True, separators=(",",":"), allow_nan=False).encode()).hexdigest()


def proof(scope, h):
    return checksum(scope, h["applied"], h["ack"], h["prefix"], h["state"])


def initial(scope):
    h = dict(**scope, version=0, tail=0, source_hash="", broker_hash="", cleared=0, applied=0,
             ack=0, prefix="", state=model.empty(), wake=None, fault="", attempts=0, error="", updated=now())
    return dict(h, proof=proof(scope, h))


def head(db, scope, create=False, lock=False):
    stmt = select(heads).filter_by(**scope)
    if create or lock:
        stmt = stmt.with_for_update()
    row = db.execute(stmt).mappings().first()
    if row:
        return dict(row)
    if create:
        # Producers and recovery commands already hold the owner FIX session lock.
        h = initial(scope)
        db.execute(heads.insert().values(**h))
        return h
    return None


def append(db, scope, h, envelope, created):
    seq = h["tail"]+1
    digest = checksum(scope, h["source_hash"], seq, created, envelope)
    db.execute(events.insert().values(**scope, seq=seq, digest=digest, created=created, envelope=envelope))
    if h["tail"] == h["ack"] and h["fault"] != "paused":
        h["wake"] = int(time())
    h.update(version=h["version"]+1, tail=seq, source_hash=digest, updated=now())
    fields = ("version","tail","source_hash","broker_hash","cleared","wake","updated")
    db.execute(heads.update().filter_by(**scope).values(**{k:h[k] for k in fields}))


def broker(db, scope, venue):
    if scope["account"] != "demo":
        return
    data = model.broker_snapshot(venue)
    if not data["orders"] and data["marks"] == model.MARKS and not head(db, scope):
        return
    h = head(db, scope, create=True)
    fingerprint = checksum(data)
    if fingerprint == h["broker_hash"]:
        return
    h["broker_hash"] = fingerprint
    append(db, scope, h, dict(version=1, kind="broker", data=data), now())
    return h


def cleared(db, scope, entries, batches):
    if scope["account"] != "demo" or not entries:
        return
    h = head(db, scope, create=True)
    before = h["tail"]
    for row in entries:
        # A legacy FIX book can materialize the same verified clearing prefix on first write.
        if row["revision"] <= h["cleared"]:
            continue
        model.require(row["revision"] == h["cleared"]+1)
        envelope = model.event_for(row)
        if envelope["kind"] == "lock":
            envelope["data"]["members"] = batches[row["receipt"]["batch"]-1]["executions"]
        h["cleared"] = row["revision"]
        append(db, scope, h, envelope, row["created"])
    return h if before != h["tail"] else None
