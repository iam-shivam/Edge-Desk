"""SQL transactional outbox for a single source in a local paper workspace.

The publisher uses its caller's transaction. A delivery lease, an independently
committed audit projection and its acknowledgement are three distinct commits.
The projection's primary key makes a retry after an ambiguous commit harmless.
The consumer never calls the trading engine or a broker.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from math import ceil, isfinite
import re
from threading import Event, Thread
import time
from uuid import uuid4

from sqlalchemy import (Float, JSON, MetaData, String, Table, and_, column,
                        func, or_, select, table)

from edgedesk.operations import interlock, tracing


STATES = ("pending", "processing", "retry", "delivered", "dead")
_TOKEN = re.compile(r"[A-Za-z0-9_.:@/-]{1,96}")
_SECRET = re.compile(r"password|passwd|secret|token|cookie|session|authorization|credential|"
                     r"api_?key|private_?key|csrf|csv|phone|email|headers?|raw_?body", re.I)

# No reflection, SELECT or second connection on the hot publishing path.
# This subset is also available inside the historical-data migration.
_PUBLICATION = table("edge_outbox_events", *[
    column(name, String) for name in
    ("account","event_id","kind","ref","trace_id","actor","fingerprint","status")],
    column("payload", JSON), column("created", Float(53)), column("next_attempt", Float(53)),
    column("parent_span", String))


def _label(value, limit, name):
    if not isinstance(value, str) or len(value) > limit or not _TOKEN.fullmatch(value):
        raise ValueError(f"Invalid {name}.")
    return value


def _metadata(payload):
    """Producers select fields. Defense in depth against nested or private objects."""
    if not isinstance(payload, dict) or len(payload) > 24:
        raise ValueError("Use a small object of event metadata.")
    for k, v in payload.items():
        if (not isinstance(k, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", k)
                or _SECRET.search(k)):
            raise ValueError("Unsupported event metadata field.")
        if v is None or type(v) is bool:
            continue
        if type(v) is int and abs(v) <= 2**53-1:
            continue
        if type(v) is str and len(v) <= 160 and v.isprintable():
            continue
        raise ValueError("Use short strings, booleans or whole numbers for event metadata.")
    if len(json.dumps(payload, ensure_ascii=False).encode("utf8")) > 2048:
        raise ValueError("Event metadata exceeds two KiB.")
    book, delta = payload.get("book"), payload.get("cash_delta", 0)
    if (book not in (None,"approval","paper","settlement") or type(delta) is not int
            or (delta and book not in ("paper","settlement"))):
        raise ValueError("Cash movements require a monetary book and signed integer paise.")
    return book, delta


def _digest(row):
    body = [row[k] for k in ("account","event_id","kind","ref","trace_id","actor","payload")]
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def enqueue(db, source, kind, ref, payload, *, trace_id=None, actor=None):
    """Publish a single fact in the same transaction as a successful domain write.

    Business references are unique per source and kind. Callers deduplicate
    commands before publishing. A collision aborts the write rather than
    silently accepting a different financial fact under the same reference.
    """
    if not db.in_transaction():
        raise RuntimeError("An open transaction is required for outbox publication.")
    _label(source, 32, "account")
    _label(kind, 64, "event kind")
    if type(ref) is int:
        ref = str(ref)
    _label(ref, 96, "business reference")
    if actor is not None:
        _label(actor, 64, "actor")
    if trace_id is not None:
        _label(trace_id, 96, "trace ID")
    _metadata(payload)
    now = time.time()
    row = dict(account=source, event_id=uuid4().hex, kind=kind, ref=ref, payload=payload,
               actor=actor, trace_id=trace_id, status="pending", created=now, next_attempt=now)
    parent = tracing.parent_span(trace_id)
    if parent:
        row["parent_span"] = parent
    db.execute(_PUBLICATION.insert().values(**row, fingerprint=_digest(row)))
    return row["event_id"]


@dataclass(frozen=True)
class Claim:
    source: str
    event_id: str
    sequence: int
    token: str
    attempts: int
    lease_until: float
    trace_id: str | None = None
    parent_span: str | None = None


class _InvalidProjection(Exception):
    pass


def _action(db, actions, row, now, action, note="", actor=None, key=None):
    db.execute(actions.insert().values(account=row["account"], event_id=row["event_id"],
               at=now, attempt=row["total_attempts"], action=action, actor=actor, note=note,
               request_key=key))


def recent_deliveries(events, account):
    e = events.c
    return (select(e.created, e.first_delivered)
            .where(e.account == account, e.first_delivered.is_not(None))
            .order_by(e.first_delivered.desc(), e.sequence.desc()).limit(100))


class Outbox:
    def __init__(self, engine, source, clock=time.time, *, lease_seconds=30, max_attempts=5,
                 retry_seconds=1):
        if (not isfinite(lease_seconds) or lease_seconds <= 0 or type(max_attempts) is not int
                or not 1 <= max_attempts <= 30 or not isfinite(retry_seconds) or retry_seconds < 0):
            raise ValueError("Invalid delivery timing or attempt limit.")
        self.engine = engine
        self.source = source
        self.clock = clock
        self.lease = lease_seconds
        self.max_attempts = max_attempts
        self.retry_seconds = retry_seconds
        self.worker = None
        self.traces = tracing.Traces()

    def start(self):
        # Delayed import also lets PaperStore publish genesis during startup.
        from edgedesk.trading.paper_store import transaction
        self._transaction = transaction
        metadata = MetaData()
        with transaction(self.engine, False) as db:
            self.events, self.audit, self.actions = [
                Table("edge_outbox_" + name, metadata, autoload_with=db)
                for name in ("events","audit","actions")]
            self.accounts = metadata.tables["edge_paper_accounts"]

    def _row(self, db, event_id):
        t = self.events.c
        return db.execute(select(self.events).where(t.account == self.source,
                          t.event_id == event_id).with_for_update()).mappings().first()

    def _lease(self, db, claim):
        if claim.source != self.source or interlock.held(db, self.source):
            return None
        row = self._row(db, claim.event_id)
        if (row is not None and row["status"] == "processing"
                and row["lease_token"] == claim.token and row["lease_until"] > self.clock()):
            return row
        return None

    def _update(self, db, row, **values):
        t = self.events.c
        db.execute(self.events.update().where(t.account == self.source,
                   t.event_id == row["event_id"]).values(**values))

    def _due(self, now):
        t = self.events.c
        return and_(t.account == self.source, or_(t.status == "pending",
                    and_(t.status == "retry", t.next_attempt <= now),
                    and_(t.status == "processing", t.lease_until <= now)))

    def claim(self):
        """Prefer older due rows. Never wait for another worker's locked row."""
        t = self.events.c
        if self.engine.dialect.name == "sqlite":
            # Avoid taking BEGIN IMMEDIATE once a second on an idle desktop.
            with self._transaction(self.engine, False) as db:
                if db.scalar(select(t.sequence).where(self._due(self.clock())).limit(1)) is None:
                    return None
        with self._transaction(self.engine) as db:
            if interlock.held(db, self.source):
                return None
            while True:
                now = self.clock()
                query = select(self.events).where(self._due(now)).order_by(t.sequence).limit(1)
                row = db.execute(query.with_for_update(skip_locked=True)).mappings().first()
                if row is None:
                    return None
                expired = row["status"] == "processing"
                recoveries = row["recoveries"] + int(expired)
                if expired and row["attempts"] >= self.max_attempts:
                    self._update(db, row, status="dead", lease_token=None, lease_until=None,
                                 recoveries=recoveries, last_error="Final delivery lease expired.")
                    _action(db, self.actions, row, now, "dead", "Final delivery lease expired.")
                    continue
                token, expires = uuid4().hex, now + self.lease
                counters = dict(attempts=row["attempts"]+1, total_attempts=row["total_attempts"]+1,
                                recoveries=recoveries)
                self._update(db, row, status="processing", lease_token=token, lease_until=expires,
                             next_attempt=None, **counters)
                _action(db, self.actions, dict(row, **counters), now, "reclaimed" if expired else "claimed")
                return Claim(self.source, row["event_id"], row["sequence"], token, counters["attempts"],
                             expires, row["trace_id"], row.get("parent_span"))

    def _projected(self, db, row):
        a = self.actions.c
        return db.scalar(select(a.id).where(a.account == self.source, a.event_id == row["event_id"],
                         a.attempt == row["total_attempts"], a.action.in_(("indexed","duplicate"))).limit(1))

    def project(self, claim):
        """Commit the financial audit consumer before acknowledging the queue."""
        with self._transaction(self.engine) as db:
            row = self._lease(db, claim)
            if not row:
                return False
            if row["fingerprint"] != _digest(row):
                raise _InvalidProjection()
            if self._projected(db, row):
                return True
            book, delta = _metadata(row["payload"])
            fact = {k:row[k] for k in ("account","event_id","sequence","kind","ref","actor","trace_id","fingerprint")}
            fact.update(book=book, cash_delta=delta)
            a = self.audit.c
            existing = db.execute(select(self.audit).where(a.account == self.source,
                                  a.event_id == row["event_id"])).mappings().first()
            now = self.clock()
            if existing is None:
                db.execute(self.audit.insert().values(**fact, indexed_at=now))
                _action(db, self.actions, row, now, "indexed")
            else:
                if any(existing[k] != v for k,v in fact.items()):
                    raise _InvalidProjection()
                self._update(db, row, duplicates=row["duplicates"]+1)
                _action(db, self.actions, row, now, "duplicate", "Existing audit entry verified.")
            return True

    def ack(self, claim):
        """Only the lease holder that verified or inserted the index may finish."""
        with self._transaction(self.engine) as db:
            row = self._lease(db, claim)
            if not row or not self._projected(db, row):
                return False
            now = self.clock()
            first = now if row["first_delivered"] is None else row["first_delivered"]
            self._update(db, row, status="delivered", delivered=now, first_delivered=first,
                         lease_until=None, lease_token=None, last_error="", deliveries=row["deliveries"]+1)
            _action(db, self.actions, row, now, "delivered")
            return True

    def fail(self, claim, error=None):
        """Drop raw exception details. Late failures cannot overwrite a new lease."""
        with self._transaction(self.engine) as db:
            row = self._lease(db, claim)
            if not row:
                return False
            now = self.clock()
            message = ("Event or projection integrity mismatch." if isinstance(error, _InvalidProjection)
                       else "Delivery failed.")
            dead = row["attempts"] >= self.max_attempts
            delay = min(300, self.retry_seconds * 2**(row["attempts"]-1))
            status = "dead" if dead else "retry"
            self._update(db, row, status=status, lease_until=None, lease_token=None, last_error=message,
                         next_attempt=None if dead else now + delay)
            _action(db, self.actions, row, now, status, message)
            return True

    def process_one(self):
        claim = self.claim()
        if not claim:
            return False
        try:
            with self.traces.consume(claim) as delivery:
                done = self.project(claim) and self.ack(claim)
                if delivery is not None:
                    delivery.set_attribute("edge.delivery.acknowledged", bool(done))
        except Exception as exc:
            self.fail(claim, exc)
        return True

    def _joined(self):
        e, a = self.events.c, self.audit.c
        joined = self.events.outerjoin(self.audit, and_(a.event_id == e.event_id, a.account == e.account))
        return select(self.events, a.indexed_at).select_from(joined).where(e.account == self.source)

    @contextmanager
    def _snapshot(self):
        """Keep pages, counters and action histories internally consistent."""
        with self._transaction(self.engine, False) as db:
            if db.dialect.name == "postgresql":
                # PostgreSQL READ COMMITTED would mix data from different
                # commits while workers are acknowledging deliveries.
                db.execution_options(isolation_level="REPEATABLE READ")
            yield db

    def _public(self, row):
        result = {k:v for k,v in row.items() if k not in ("lease_token","fingerprint","account","parent_span")}
        result["integrity"] = row["fingerprint"] == _digest(row)
        if not result["integrity"]:
            # A damaged envelope may no longer contain only allowlisted data.
            result.update(payload={}, actor=None, trace_id=None)
        result["indexed"] = row["indexed_at"] is not None
        result["age"] = max(0, self.clock() - row["created"])
        return result

    def list_events(self, after=0, limit=50, status=None, kind=None, before=None, trace_id=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Choose a page size from 1 to 100.")
        for n in (after, before if before is not None else 0):
            if type(n) is not int or not 0 <= n < 2**63:
                raise ValueError("Use nonnegative sequence numbers.")
        t = self.events.c
        query = self._joined().where(t.sequence > after)
        if before is not None:
            query = query.where(t.sequence < before)
        if status:
            if status not in STATES:
                raise ValueError("Unknown delivery status.")
            query = query.where(t.status == status)
        if kind:
            query = query.where(t.kind == _label(kind,64,"event kind"))
        if trace_id:
            query = query.where(t.trace_id == _label(trace_id,96,"trace ID"))
        with self._snapshot() as db:
            cursor = db.scalar(select(func.max(t.sequence)).where(t.account == self.source)) or 0
            rows = db.execute(query.where(t.sequence <= cursor).order_by(t.sequence.desc())
                              .limit(limit + 1)).mappings().all()
        more = len(rows) > limit
        return dict(items=[self._public(r) for r in rows[:limit]], cursor=cursor, has_more=more,
                    next_before=rows[limit-1]["sequence"] if more else None)

    @staticmethod
    def _event_id(event_id):
        if not isinstance(event_id, str) or not re.fullmatch("[a-f0-9]{32}", event_id):
            raise LookupError("Event unavailable for this account.")

    def _detail(self, db, event_id):
        row = db.execute(self._joined().where(self.events.c.event_id == event_id)).mappings().first()
        if row is None:
            raise LookupError("Event unavailable for this account.")
        a = self.actions.c
        actions = db.execute(select(a.action,a.at,a.actor,a.note,a.attempt).where(
            a.account == self.source, a.event_id == event_id).order_by(a.id.desc())).mappings()
        return dict(self._public(row), actions=[dict(r) for r in actions])

    def detail(self, event_id):
        self._event_id(event_id)
        with self._snapshot() as db:
            return self._detail(db, event_id)

    def _manual(self, event_id, actor, note, key, operation, required):
        from edgedesk.trading.paper_store import Conflict
        self._event_id(event_id)
        _label(actor, 64, "operator")
        note = note.strip() if isinstance(note, str) else ""
        if not 1 <= len(note) <= 240 or not note.isprintable():
            raise ValueError("Give a printable reason up to 240 characters.")
        if key is not None and (not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key)):
            raise ValueError("Use a simple request key up to 96 characters.")
        with self._transaction(self.engine) as db:
            # Serialize the operator key across different event IDs as well.
            account = self.accounts.c.account
            db.execute(select(account).where(account == self.source).with_for_update()).one()
            interlock.require_open(db, self.source)
            row = self._row(db, event_id)
            if not row:
                raise LookupError("Event unavailable for this account.")
            if key is not None:
                a = self.actions.c
                prior = db.execute(select(a.action,a.event_id,a.note).where(a.account == self.source,
                                   a.actor == actor, a.request_key == key)).first()
                if prior:
                    if tuple(prior) != (operation, event_id, note):
                        raise Conflict("That request key was used for another operation.")
                    return dict(self._detail(db, event_id), replayed=True)
            if row["status"] != required:
                raise Conflict(f"Only {required} events can be requeued with this action.")
            now = self.clock()
            self._update(db, row, status="pending", attempts=0, next_attempt=now,
                         last_error="", delivered=None)
            _action(db, self.actions, row, now, operation, note, actor, key)
            return dict(self._detail(db, event_id), replayed=False)

    def retry(self, event_id, actor, note, *, key=None):
        return self._manual(event_id, actor, note, key, "manual_retry", "dead")

    def replay(self, event_id, actor, note, *, key=None):
        return self._manual(event_id, actor, note, key, "replay", "delivered")

    def overview(self):
        e, a = self.events.c, self.audit.c
        counts = dict.fromkeys(STATES, 0)
        cash = dict(paper=0, settlement=0)
        with self._snapshot() as db:
            for status, count in db.execute(select(e.status,func.count()).where(
                    e.account == self.source).group_by(e.status)):
                counts[status] = count
            indexed = 0
            for book, n, delta in db.execute(select(a.book,func.count(),func.sum(a.cash_delta)).where(
                    a.account == self.source).group_by(a.book)):
                indexed += n
                if book in cash:
                    cash[book] = int(delta)
            cursor, duplicates = db.execute(select(func.max(e.sequence),func.sum(e.duplicates)).where(
                e.account == self.source)).one()
            oldest = db.scalar(select(func.min(e.created)).where(e.account == self.source,
                                                                 e.status != "delivered"))
            kinds = db.scalars(select(e.kind).where(e.account == self.source).distinct().order_by(e.kind)).all()
            recent = db.execute(recent_deliveries(self.events, self.source))
            delays = sorted(max(0, end-start)*1000 for start,end in recent)
        p95 = round(delays[ceil(len(delays)*.95)-1], 2) if delays else None
        worker = (self.worker.status() if self.worker else
                  dict(enabled=False, alive=False, heartbeat=None, last_error=""))
        return dict(counts=counts, total=sum(counts.values()), indexed=indexed, duplicates=duplicates or 0,
                    cash=cash, cursor=cursor or 0, kinds=kinds, delivery_p95_ms=p95, worker=worker,
                    oldest_age=max(0,self.clock()-oldest) if oldest is not None else 0)


class OutboxWorker:
    """A local polling thread. Durable claims survive process loss.

    Heartbeats are local to this process, so idle checks write nothing to disk.
    """
    def __init__(self, store, *, interval=1):
        if not isfinite(interval) or interval <= 0:
            raise ValueError("Choose a positive poll interval.")
        self.store, self.interval = store, interval
        self.thread = None
        self._stop, self._wake = Event(), Event()
        self.heartbeat, self.last_error = None, ""
        store.worker = self

    def status(self):
        return dict(enabled=self.thread is not None and not self._stop.is_set(),
                    alive=self.is_alive(), heartbeat=self.heartbeat, last_error=self.last_error)

    def is_alive(self):
        return bool(self.thread and self.thread.is_alive())

    def wake(self):
        self._wake.set()

    def _run(self):
        while not self._stop.is_set():
            self._wake.clear()
            self.heartbeat = self.store.clock()
            try:
                worked = self.store.process_one()
                self.last_error = ""
                if worked:
                    continue
            except Exception:
                self.last_error = "Delivery worker deferred a database operation."
            self._wake.wait(self.interval)

    def start(self):
        if self.is_alive():
            return
        self._stop.clear()
        self.thread = Thread(target=self._run, name="edge-outbox-worker", daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()
        self.wake()
        if self.thread:
            self.thread.join(timeout=5)
