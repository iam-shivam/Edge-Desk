"""Durable ordered paper consumer. Projection commit and acknowledgement are distinct."""
from copy import deepcopy
from threading import Event, Thread
from time import time
import logging

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.operations import interlock
from edgedesk.settlement import lifecycle as model, lifecycle_outbox as queue
from edgedesk.settlement.lifecycle_schema import heads, events
from edgedesk.trading import fix_schema
from edgedesk.trading.paper_store import Conflict, transaction

ATTEMPTS = 3
INVALID = (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError)


def save(db, scope, h):
    h["version"] += 1
    h["updated"] = queue.now()
    db.execute(heads.update().filter_by(**scope).values(**{k:v for k,v in h.items() if k not in scope}))


def verify_event(scope, previous, row, seq):
    model.require(row and row["seq"] == seq and row["digest"] == queue.checksum(
        scope, previous, seq, row["created"], row["envelope"]))


def transition(db, scope, h):
    """Either apply exactly one event or acknowledge an existing application."""
    model.require(h["proof"] == queue.proof(scope, h))
    seq = h["ack"]+1
    row = db.execute(select(events).filter_by(**scope, seq=seq)).mappings().first()
    if seq == h["applied"]:
        # Restart after commit. Only acknowledge the exact envelope that was applied.
        previous = db.scalar(select(events.c.digest).filter_by(**scope, seq=seq-1)) if seq>1 else ""
        verify_event(scope, previous, row, seq)
        model.require(h["prefix"] == row["digest"])
        h["ack"] = seq
        result = "ack"
    else:
        verify_event(scope, h["prefix"], row, seq)
        if h["fault"] == "reject":
            raise ValueError("Simulated delivery rejection")
        state = deepcopy(h["state"])
        model.consume(state, row["envelope"])
        model.risk_view(state)
        h.update(state=state, applied=seq, prefix=row["digest"])
        result = "apply"
        if h["fault"] == "interrupt":
            h["fault"] = "paused"
    h.update(proof=queue.proof(scope, h), attempts=0, error="")
    return result


class Worker:
    def __init__(self, engine, account, clock=time):
        self.engine, self.account, self.clock = engine, account, clock
        self.stop = Event()
        self.thread = None
        self.monitor = None
        self.counts = dict(apply=0, ack=0, retry=0, dead=0, storage_errors=0)

    def revision(self, owner):
        # Each stream version is monotone, including archived settlement updates.
        with transaction(self.engine, False) as db:
            scope = dict(account=self.account, owner=owner)
            fix = db.scalar(select(fix_schema.sessions.c.revision).filter_by(**scope)) or 0
            total = db.scalar(select(func.sum(heads.c.version)).select_from(heads).filter_by(**scope)) or 0
            return fix + int(total) + (self.monitor.revision(db, owner) if self.monitor else 0)

    def step(self, owner, epoch):
        if self.account != "demo":
            return None
        scope = dict(account=self.account, owner=owner, epoch=epoch)
        with transaction(self.engine, True) as db:
            interlock.require_open(db, self.account)
            h = queue.head(db, scope, lock=True)
            now = int(self.clock())
            if not h or h["wake"] is None or h["wake"] > now or h["ack"] >= h["tail"]:
                return None
            try:
                result = transition(db, scope, h)
                h["wake"] = now if h["ack"] < h["tail"] and h["fault"] != "paused" else None
            except INVALID:
                h["attempts"] += 1
                h["error"] = ("Simulated rejection" if h["fault"] == "reject" else
                              "Envelope or checkpoint validation failed")
                if h["attempts"] >= ATTEMPTS:
                    h.update(fault="dead", wake=None)
                    result = "dead"
                else:
                    h["wake"] = now + 2**(h["attempts"]-1)
                    result = "retry"
            save(db, scope, h)
        self.counts[result] += 1
        return result

    def scan(self):
        if self.account != "demo":
            return
        with transaction(self.engine, False) as db:
            due = db.execute(select(heads.c.owner, heads.c.epoch).where(
                heads.c.account == self.account, heads.c.wake <= int(self.clock()))
                .order_by(heads.c.wake, heads.c.updated).limit(32)).all()
        for owner, epoch in due:
            for _ in range(16):
                if self.step(owner, epoch) not in ("apply","ack"):
                    break
        if self.monitor:
            self.monitor.poll()

    def loop(self):
        while not self.stop.is_set():
            try:
                self.scan()
            except Conflict:
                pass  # Account recovery interlock.
            except SQLAlchemyError:
                self.counts["storage_errors"] += 1
                logging.warning("Lifecycle storage unavailable. Retrying committed checkpoints.")
            self.stop.wait(1)

    def start(self):
        self.stop.clear()
        self.thread = Thread(target=self.loop, name="paper-lifecycle", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()

    def metrics(self):
        up = int(bool(self.thread and self.thread.is_alive()))
        return ((self.monitor.metrics() if self.monitor else "") +
                f"# TYPE edge_lifecycle_worker_up gauge\nedge_lifecycle_worker_up {up}\n" +
                "".join(f"# TYPE edge_lifecycle_{k}_total counter\nedge_lifecycle_{k}_total {v}\n"
                        for k,v in self.counts.items()))
