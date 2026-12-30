"""Transactional single-account simulator. No order transport or broker credentials."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
import os
from pathlib import Path
from threading import Event, Lock

from alembic import command as migrations
from alembic.config import Config
from sqlalchemy import MetaData, Table, URL, create_engine, select, text
from sqlalchemy.exc import TimeoutError as PoolTimeout

from edgedesk.operations import financial_events, interlock, tracing
from edgedesk.trading import oms_core
from edgedesk.trading import paper_seed
from edgedesk.trading.exchange_journal import ExchangeJournal
from edgedesk.paths import ROOT
from edgedesk.market.research import now, IST


class Conflict(ValueError):
    """A previously used key describes another intent."""


def database_engine(filename=None):
    """Explicit PostgreSQL settings take precedence over default local storage."""
    if filename is None and os.getenv("EDGE_PG_HOST"):
        if not os.getenv("EDGE_PG_PASSWORD"):
            raise RuntimeError("Set EDGE_PG_PASSWORD when using PostgreSQL")
        url = URL.create("postgresql+psycopg", host=os.environ["EDGE_PG_HOST"],
                         port=int(os.getenv("EDGE_PG_PORT", "5432")),
                         username=os.getenv("EDGE_PG_USER", "edge_paper"),
                         password=os.environ["EDGE_PG_PASSWORD"],
                         database=os.getenv("EDGE_PG_DATABASE", "edge_paper"))
        return create_engine(url, pool_pre_ping=True, hide_parameters=True,
                             connect_args={"connect_timeout": 6})
    if filename is None and any(k.startswith("EDGE_PG_") for k in os.environ):
        raise RuntimeError("PostgreSQL configuration incomplete. Set EDGE_PG_HOST.")
    path = Path(filename or ROOT / "local" / "paperdesk.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)), hide_parameters=True,
                           connect_args={"check_same_thread": False, "timeout": 20})
    # A local SQLite file has one writer. Wait before checking a connection out
    # of the pool. BEGIN IMMEDIATE still protects against other processes.
    engine._edge_writer = Lock()
    return engine


@contextmanager
def _write_slot(engine, write):
    gate = getattr(engine, "_edge_writer", None) if write else None
    if gate is None:
        yield
        return
    if not gate.acquire(timeout=20):
        raise PoolTimeout("SQLite writer busy")
    try:
        yield
    finally:
        gate.release()


@contextmanager
def transaction(engine, write=True):
    with tracing.database(engine.dialect.name, write), _write_slot(engine, write), engine.connect() as db:
        if engine.dialect.name == "sqlite":
            # Request the write lock before reading available funds.
            db.exec_driver_sql("PRAGMA foreign_keys=ON")
            db.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
        elif write:
            # PostgreSQL otherwise begins lazily on the first statement.
            # A publisher may be that first statement and requires an active
            # transaction. Read paths can still choose isolation before use.
            db.begin()
        try:
            yield db
            db.commit()
        except BaseException:
            db.info.pop("paper_changes", None)
            db.rollback()
            raise
        else:
            # Hints only. Consumers also check the durable SQL high water mark.
            for changed in db.info.pop("paper_changes", ()):
                changed.set()


def fresh(stamp, when):
    """Paper scanner admits at most one fill opportunity per completed five-minute bar."""
    if not stamp:
        return False
    t = datetime.fromisoformat(when).astimezone(IST)
    end = datetime.fromisoformat(stamp).astimezone(IST)
    return (end.date() == t.date() and t.weekday() < 5
            and 560 <= end.hour*60+end.minute <= 930 and end.minute % 5 == 0
            and end.second == 0 and timedelta(0) <= t - end < timedelta(minutes=6))


def execute(state, cmd, at, scanner):
    """All deterministic checks are replayed at the original decision time."""
    if scanner and cmd["action"] in ("exchange", "algo", "route"):
        raise ValueError("The simulated exchange requires the demo source.")
    if scanner and cmd["action"] in ("tick", "order"):
        symbol = cmd["symbol"]
        marks = state.get("marks", {})
        if cmd["action"] == "tick":
            stamp = cmd.get("bar")
            if not fresh(stamp, at) or (symbol in marks and stamp <= marks[symbol]):
                raise ValueError("Bar is stale or out of order.")
        elif not fresh(marks.get(symbol), at):
            raise ValueError("Await a recent completed scanner bar for this stock.")
    receipt = oms_core.apply(state, {k:v for k,v in cmd.items() if k != "bar"}, at)
    if scanner and cmd["action"] == "tick":
        state.setdefault("marks", {})[cmd["symbol"]] = cmd["bar"]
    return receipt


class PaperStore:
    def __init__(self, engine, source="demo", clock=now, cash=10_000_000):
        self.engine = engine
        self.source = source
        self.scanner = source != "demo"
        self.clock = clock
        self.cash = cash
        self.changed = Event()
        self.dialect = engine.dialect.name

    def start(self):
        config = Config(str(ROOT / "alembic.ini"))
        with transaction(self.engine) as db:
            if self.dialect == "postgresql":
                db.execute(text("SELECT pg_advisory_xact_lock(76819073)"))
            config.attributes["connection"] = db
            migrations.upgrade(config, "head")
            self.depth = ExchangeJournal(self.source)
            metadata = MetaData()
            self.accounts, self.events, self.postings = [
                Table("edge_paper_" + name, metadata, autoload_with=db)
                for name in ("accounts", "events", "postings")]
            if db.execute(select(self.accounts.c.account).where(
                    self.accounts.c.account == self.source)).first():
                return
            at = self.clock().isoformat()
            genesis = paper_seed.opening(not self.scanner, self.cash)
            state = paper_seed.initialize(genesis, at)
            db.execute(self.accounts.insert().values(account=self.source, revision=0,
                                                       updated=at, snapshot=state))
            interlock.initialize(db, self.source)
            self._record(db, 0, "genesis", at, genesis, {}, True, state["journal"])

    def _record(self, db, revision, key, at, cmd, receipt, accepted, entries):
        db.execute(self.events.insert().values(account=self.source, revision=revision,
                   intent=key, at=at, command=cmd, receipt=receipt, accepted=accepted))
        if entries:
            db.execute(self.postings.insert(), [dict(row, account=self.source, revision=revision)
                                                for row in entries])
        financial_events.paper(db, self.source, revision, key, at, cmd, receipt, accepted, entries)
        db.info.setdefault("paper_changes", set()).add(self.changed)

    def _row(self, db, locked):
        stmt = select(self.accounts).where(self.accounts.c.account == self.source)
        if locked:
            stmt = stmt.with_for_update()
        return db.execute(stmt).mappings().one()

    def _result(self, row, at):
        state = deepcopy(row["snapshot"])
        oms_core.roll_day(state, at)
        view = oms_core.view(state)
        if self.scanner:
            for symbol, quote in view["quotes"].items():
                quote["at"] = state.get("marks", {}).get(symbol)
                quote["fresh"] = fresh(quote["at"], at)
        return dict(mode="paper", storage=self.dialect, source=self.source,
                    feed="scanner" if self.scanner else "simulated",
                    revision=row["revision"], as_of=row["updated"], account=view)

    def read(self):
        with transaction(self.engine, False) as db:
            row = self._row(db, False)
        return self._result(row, self.clock().isoformat())

    def submit(self, key, cmd):
        with transaction(self.engine) as db:
            return self.submit_in(db, key, cmd)

    def submit_in(self, db, key, cmd, *, preview=False, market=None, observed=None):
        """Use the caller's account transaction. A preview validates without posting."""
        row = self._row(db, True)
        interlock.require_open(db, self.source)
        at = self.clock().isoformat()
        seen = db.execute(select(self.events).where(
            self.events.c.account == self.source, self.events.c.intent == key)).mappings().first()
        if seen:
            original = seen["command"].copy()
            if observed and original["action"] in ("algo","route"):
                for field in observed:
                    original.pop(field, None)
            if market is not None and original["action"] == "exchange":
                # Liquidity is a server observation, never part of client intent.
                original.pop("market", None)
            if original != cmd:
                raise Conflict("Idempotency key already used for a different request.")
            return dict(self._result(row, at), receipt=seen["receipt"],
                        accepted=seen["accepted"], replayed=True)
        if market is not None:
            cmd = dict(cmd, market=market)
        if observed:
            cmd = dict(cmd, **observed)
        state = deepcopy(row["snapshot"])
        offset = len(state["journal"])
        revision = row["revision"] + 1
        try:
            receipt = execute(state, cmd, at, self.scanner)
        except ValueError as exc:
            accepted = False
            state = row["snapshot"]
            receipt = dict(action=cmd["action"], message=str(exc))
        else:
            accepted = True
            if not oms_core.view(state)["integrity"]["ok"]:
                raise RuntimeError("Unbalanced transaction")
        latest = dict(updated=at, revision=revision, snapshot=state)
        if not preview:
            self._record(db, revision, key, at, cmd, receipt, accepted, state["journal"][offset:])
            if not self.scanner:
                self.depth.record_account(db, row["snapshot"], state, revision, at, cmd, receipt, accepted)
            db.execute(self.accounts.update().where(self.accounts.c.account == self.source).values(**latest))
        return dict(self._result(latest, at), receipt=receipt, accepted=accepted, replayed=False)

    def stream_updates(self, after=None, limit=128):
        """Read committed decisions in revision order, without intents or command bodies."""
        t = self.events.c
        fields = (t.revision, t.at, t.accepted, t.receipt)
        query = select(*fields).where(t.account == self.source, t.revision > 0)
        if after is None:
            query = query.order_by(t.revision.desc())
        else:
            query = query.where(t.revision > after).order_by(t.revision)
        with transaction(self.engine, False) as db:
            rows = db.execute(query.limit(limit)).mappings().all()
        if after is None:
            rows.reverse()
        return [dict(type="account", revision=r["revision"], at=r["at"],
                     key=f"account:{self.source}:{r['revision']}:{r['at']}",
                     action=r["receipt"]["action"], message=r["receipt"]["message"],
                     accepted=r["accepted"]) for r in rows]

    def reconcile(self):
        """Rebuild balances and orders from original events. Never repair silently."""
        with transaction(self.engine) as db:
            row = self._row(db, True)
            events = db.execute(select(self.events).where(
                self.events.c.account == self.source).order_by(self.events.c.revision)).mappings().all()
            postings = db.execute(select(self.postings).where(
                self.postings.c.account == self.source).order_by(self.postings.c.id)).mappings().all()
        errors = []
        if not events or events[0]["revision"] != 0 or len(events) != row["revision"] + 1:
            return dict(ok=False, errors=["Missing account events."])
        rebuilt = paper_seed.initialize(events[0]["command"], events[0]["at"])
        entries = [dict(item, revision=0) for item in rebuilt["journal"]]
        for i, event in enumerate(events[1:], 1):
            working = deepcopy(rebuilt)
            try:
                result = execute(working, event["command"], event["at"], self.scanner)
            except ValueError as exc:
                result = dict(action=event["command"]["action"], message=str(exc))
                accepted = False
            else:
                accepted = True
                entries.extend(dict(item, revision=i) for item in working["journal"][len(rebuilt["journal"]):])
                rebuilt = working
            if (i != event["revision"] or accepted != event["accepted"] or result != event["receipt"]):
                errors.append(f"Decision differs at revision {i}.")
        if rebuilt != row["snapshot"]:
            errors.append("Account projection differs from event replay.")
        stored = [{k:v for k,v in item.items() if k != "account"} for item in postings]
        if stored != entries:
            errors.append("Stored postings differ from the replayed journal.")
        errors.extend(oms_core.view(rebuilt)["integrity"]["errors"])
        return dict(ok=not errors, revision=row["revision"], decisions=len(events)-1,
                    postings=len(postings), errors=errors)
