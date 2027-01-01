"""Pin one recorded time for all financial facts in one producer transaction."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import select

from edgedesk.settlement.accounting_schema import cuts, SCOPE
from edgedesk.settlement.lifecycle_outbox import checksum
from edgedesk.settlement.lifecycle import require


def utc(stamp):
    return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def clock():
    return datetime.now(timezone.utc)


def boundary(scope, prior, seq, stamp, legacy, source):
    return checksum("cut-v1", scope, prior, seq, stamp, legacy, source)


def record(db, head, *, legacy=False):
    if not head:
        return
    scope = {k: head[k] for k in SCOPE}
    last = db.execute(select(cuts).filter_by(**scope).order_by(cuts.c.seq.desc()).limit(1)).mappings().first()
    now = clock()
    if last:
        require(head["tail"] > last["seq"])
        now = max(now, datetime.fromisoformat(last["recorded"]) + timedelta(microseconds=1))
    stamp = utc(now)
    digest = boundary(scope, last["digest"] if last else "", head["tail"], stamp, legacy, head["source_hash"])
    db.execute(cuts.insert().values(**scope, seq=head["tail"], recorded=stamp, legacy=legacy, digest=digest))


def verify(scope, rows, boundaries):
    previous, stamp, index = "", "", 0
    for cut in boundaries:
        seq, recorded = cut["seq"], cut["recorded"]
        require(index < seq <= len(rows) and recorded > stamp and (not index or not cut["legacy"]))
        instant = datetime.fromisoformat(recorded)
        require(instant.tzinfo and utc(instant) == recorded)
        previous = boundary(scope, previous, seq, recorded, cut["legacy"], rows[seq-1]["digest"])
        require(cut["digest"] == previous)
        stamp, index = recorded, seq
    require(index == len(rows))
