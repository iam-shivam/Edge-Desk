"""Per-trader journal, transactional admission and restart-safe margin call escalation."""
from hashlib import sha256
import json
import logging
from threading import Event, Thread
from time import time

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.operations import interlock
from edgedesk.risk import margin_engine as model
from edgedesk.risk.margin_schema import books, journal
from edgedesk.trading import fix_store
from edgedesk.trading.paper_store import Conflict, transaction


class Damaged(ValueError):
    pass


def digest(*fields):
    return sha256(json.dumps(fields, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def wake(state):
    if state["call"] and state["status"] == "MARGIN_CALL":
        return state["call"]["deadline"] - state["offset"]
    due = state["next_slice"]
    return due-state["offset"] if due is not None else None


def snapshot(db, scope, command):
    stmt = select(fix_store.sessions).filter_by(**scope).with_for_update(read=True)
    row = db.execute(stmt).mappings().first()
    if row is None:
        raise Conflict("Log on and fill a paper order in FIX gateway first.")
    book = fix_store.Book.load(db, (scope["account"], scope["owner"]), row)
    if command["epoch"] != book.epoch or command["fix_revision"] != book.revision:
        raise Conflict("The FIX book changed. Refresh before importing.")
    session = book.session
    if session.snapshot()["drop_copy"]["differences"]:
        raise Conflict("Resolve FIX reconciliation differences before importing.")
    return dict(positions=session.broker.state["positions"], marks=session.broker.marks,
                epoch=book.epoch, revision=book.revision)


class Book:
    def __init__(self, db, scope, at, create, as_of=None):
        self.historical = None
        self.scope = scope
        self.revision = 0
        self.seen = {}
        self.history = []
        if create:
            dialect = postgresql if db.dialect.name == "postgresql" else sqlite
            db.execute(dialect.insert(books).values(**scope, opened=at, revision=0,
                       digest=digest(scope, at)).on_conflict_do_nothing())
        stmt = select(books).filter_by(**scope)
        if db.dialect.name == "postgresql":
            stmt = stmt.with_for_update(read=not create)
        row = db.execute(stmt).mappings().first()
        opened = row["opened"] if row else at
        self.state = model.new(opened)
        self.digest = digest(scope, opened)
        if not row:
            return
        events = select(journal).filter_by(**scope).order_by(journal.c.revision)
        try:
            for saved in db.execute(events).mappings():
                receipt = self.record(saved["request_id"], saved["command"], saved["created"])
                if saved["revision"] != self.revision or saved["receipt"] != receipt:
                    raise Damaged("Inconsistent margin receipt.")
                if as_of == self.revision:
                    # apply() always builds a new state. Verify the entire tail before serving this one.
                    self.historical = self.state, saved["created"]
            if (self.digest, self.revision, wake(self.state)) != (row["digest"], row["revision"], row["wake"]):
                raise Damaged("Inconsistent margin history.")
        except (KeyError, TypeError, ValueError, OverflowError, IndexError) as exc:
            raise Damaged("Cannot verify margin events.") from exc

    def record(self, key, command, at, db=None):
        self.state, result = model.apply(self.state, command, at)
        self.revision += 1
        receipt = dict(revision=self.revision, **result)
        self.history.append(receipt)
        self.seen[key] = (command, receipt)
        self.digest = digest(self.digest, key, command, receipt, at)
        if db is not None:
            db.execute(journal.insert().values(**self.scope, revision=self.revision, request_id=key,
                                              command=command, created=at, receipt=receipt))
            db.execute(books.update().filter_by(**self.scope).values(
                revision=self.revision, digest=self.digest, wake=wake(self.state)))
        return receipt


def approve_in(db, account, maker, proposal_id, command, *, preview):
    """Run only within the existing maker/checker transaction, against the maker's book."""
    if account != "demo" or command["action"] not in ("pledge", "release", "haircut"):
        raise Conflict("Only simulated collateral changes can be approved here.")
    interlock.require_open(db, account)
    at = int(time())
    book = Book(db, dict(account=account, owner=str(maker)), at, not preview)
    if command["expected"] != book.revision:
        raise Conflict("The maker's margin balances changed. Request a fresh review.")
    key = f"approval:{proposal_id}"
    if key in book.seen:
        raise Conflict("Collateral approval already posted.")
    symbol = command["symbol"]
    previous = model.collateral(book.state, symbol)
    book.record(key, command, at, None if preview else db)
    updated = model.collateral(book.state, symbol)
    effect = dict(previous=previous, updated=updated)
    return effect, dict(revision=book.revision, collateral=updated)


class Store:
    def __init__(self, engine, account, clock=time):
        self.engine, self.account, self.clock = engine, account, clock
        self.stop = Event()
        self.thread = None
        self.errors = self.escalations = self.steps = 0

    def revision(self, owner):
        with transaction(self.engine, False) as db:
            return db.scalar(select(books.c.revision).filter_by(account=self.account, owner=owner)) or 0

    def run(self, owner, command=None, key=None, *, preview=False, scenario=(-1000, 300, 500),
            deadline=False, before=None, as_of=None):
        if as_of is not None and (command is not None or deadline):
            raise Conflict("Historical replay is read-only.")
        if (deadline or command is not None) and self.account != "demo":
            raise Conflict("Margin changes require a paper demo account.")
        writing = deadline or (command is not None and not preview)
        scope = dict(account=self.account, owner=owner)
        with transaction(self.engine, writing) as db:
            if writing:
                interlock.require_open(db, self.account)
            at = int(self.clock())
            book = Book(db, scope, at, writing, as_of)
            at = int(self.clock())  # A deadline can cross while waiting for the row lock.
            if deadline:
                due = wake(book.state)
                if due is None or due > at:
                    return False
                action = "deadline" if book.state["status"] == "MARGIN_CALL" else "liquidate"
                book.record(f"{action}:{book.revision}", {"action":action}, at, db)
                return action
            receipt, replayed = None, False
            if command is not None:
                saved = book.seen.get(key)
                if saved and not preview:
                    old, receipt = saved
                    if {k:v for k,v in old.items() if k != "snapshot"} != command:
                        raise Conflict("Use another key for a different instruction.")
                    replayed = True
                else:
                    if command["expected"] != book.revision:
                        raise Conflict("Margin book changed. Refresh and review the new balances.")
                    if command["action"] == "import":
                        command = dict(command, snapshot=snapshot(db, scope, command))
                    receipt = book.record(key, command, at, db if writing else None)
            state, revision = book.state, book.revision
            if as_of is not None:
                if book.historical is None:
                    raise Conflict("Choose a saved revision in this margin account.")
                state, at = book.historical
                revision = as_of
            history = [e for e in reversed(book.history[:revision]) if before is None or e["revision"] < before]
            page = history[:50]
            return dict(**model.report(state, at), revision=revision, preview=preview,
                        historical=as_of is not None, head_revision=book.revision,
                        replayed=replayed, receipt=receipt, history=page, verified=True,
                        next_before=page[-1]["revision"] if len(history) > len(page) else None,
                        scenario=model.stress(state, *scenario))

    def scan(self):
        with transaction(self.engine, False) as db:
            owners = db.scalars(select(books.c.owner).where(books.c.account == self.account,
                                books.c.wake <= int(self.clock())).order_by(books.c.wake).limit(64)).all()
        for owner in owners:
            try:
                action = self.run(owner, deadline=True)
                if action == "deadline":
                    self.escalations += 1
                elif action == "liquidate":
                    self.steps += 1
            except (Damaged, SQLAlchemyError):
                self.errors += 1
                logging.warning("Cannot verify or update a margin call. Retrying on the next scan.")

    def worker(self):
        while not self.stop.is_set():
            try:
                self.scan()
            except (Conflict, SQLAlchemyError):
                self.errors += 1
            self.stop.wait(5)

    def start(self):
        self.stop.clear()
        self.thread = Thread(target=self.worker, name="paper-margin", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()

    def metrics(self):
        return (f"# TYPE edge_margin_worker_up gauge\nedge_margin_worker_up {int(bool(self.thread and self.thread.is_alive()))}\n"
                f"# TYPE edge_margin_escalations_total counter\nedge_margin_escalations_total {self.escalations}\n"
                f"# TYPE edge_margin_liquidation_steps_total counter\nedge_margin_liquidation_steps_total {self.steps}\n"
                f"# TYPE edge_margin_errors_total counter\nedge_margin_errors_total {self.errors}\n")
