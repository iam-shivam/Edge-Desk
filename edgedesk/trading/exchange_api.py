"""Paper-only recovery views. Replay never routes a historical order."""
from subprocess import TimeoutExpired
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from edgedesk.diagnostics import check_exchange
from edgedesk.market.research import SYMS
from edgedesk.trading import execution_quality, routing
from edgedesk.trading.exchange_journal import HistoryError, INTERVAL, check_event
from edgedesk.trading.paper_store import transaction

BASE = "/api/v1/paper"
Sequence = Annotated[int, Query(ge=1, le=2**53-1)]


class Drill(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _check(store, symbol):
    if store.scanner:
        raise HTTPException(403, "Start Paper Desk with the demo source to use the simulated exchange.")
    if symbol not in SYMS:
        raise HTTPException(422, "Choose a watchlist symbol.")


def _review(db, journal, symbol, paper):
    """Replay from the beginning and independently align each customer leg."""
    events = journal.events
    where = journal.scope(events, symbol)
    size = db.scalar(select(func.count()).select_from(events).where(where))
    cursor, _, stats = journal.replay(db, symbol, audit=True)
    if size != cursor.seq:
        raise HistoryError("Exchange sequence count mismatch.")
    base = db.execute(select(events.c.revision, events.c.kind).where(
        where, events.c.seq == 1)).first()
    expected, observed = {}, {}
    if base or symbol.startswith("@"):
        # Legacy depths can have fills from before journaling was introduced.
        # Routed venues have always required a print for every child fill.
        first = 0 if symbol.startswith("@") else base.revision + (base.kind == "FLOW")
        orders = {o["id"]:o for o in paper["view"]["orders"]}
        for f in paper["fills"]:
            venue = orders[f["order_id"]].get("venue_id")
            lane = routing.stream(f["symbol"], venue) if venue else f["symbol"]
            if (lane == symbol and f["revision"] >= first
                    and f["id"].count("-") == 2):
                expected[f["id"]] = (f["qty"], f["price"])
        for revision, body in db.execute(select(events.c.revision, events.c.body).where(
                where, events.c.kind.in_(("ORDER","REPLACE","MATCH")))):
            for leg, trade in enumerate(body["prints"], 1):
                if trade["order_id"]:
                    key = f"{revision}-{trade['order_id']}-{leg}"
                    if key in observed:
                        raise HistoryError("Duplicate exchange fill reference.")
                    observed[key] = (trade["qty"], trade["price"])
    audit = paper["audit"]
    errors = list(audit["errors"])
    if expected != observed:
        errors.append("Exchange trades differ from settlement replay.")
    return dict(ok=not errors and not stats["warnings"], errors=errors, fills=len(observed),
                revision=paper["revision"], ledger_ok=audit["ok"], postings=audit["postings"],
                **stats)


def router(venue, trades, token):
    routes = APIRouter(prefix=BASE)
    store = venue.store

    @routes.get("/recovery")
    def history(symbol: str, at: Sequence | None = None, count: Annotated[int, Query(ge=1, le=20)]=1):
        _check(store, symbol)
        if symbol in venue.blocked:
            raise HistoryError(venue.blocked[symbol])
        journal = store.depth
        with transaction(store.engine, False) as db:
            if store.dialect == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            try:
                head, _ = journal.head(db, symbol)
                _, frames, stats = journal.replay(db, symbol, at, count=count)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            s, e = journal.snapshots, journal.events
            snapshots = db.execute(select(s.c.seq, s.c.at).where(
                journal.scope(s, symbol)).order_by(s.c.seq.desc()).limit(10)).mappings().all()
            total = db.scalar(select(func.count()).select_from(s).where(journal.scope(s, symbol)))
            timeline = db.execute(select(e.c.seq, e.c.at, e.c.kind, e.c.revision).where(
                journal.scope(e, symbol), e.c.seq <= (at or head)).order_by(e.c.seq.desc()).limit(12))
            return dict(symbol=symbol, symbols=list(SYMS), head=head, interval=INTERVAL,
                        frames=frames, snapshots=[dict(r) for r in snapshots], snapshot_count=total,
                        timeline=[dict(r) for r in timeline.mappings()], stats=stats,
                        startup=venue.recovered.get(symbol), csrf=token)

    @routes.get("/recovery/verify")
    def verify(symbol: str):
        _check(store, symbol)
        with transaction(store.engine) as db:
            paper = trades.settlement._paper(db, store)
            result = _review(db, store.depth, symbol, paper)
            if result["through"]:
                row = store._row(db, False)
                store.depth.current(db, symbol, row["snapshot"])
            return result

    @routes.post("/recovery/drill")
    def crash_drill(body: Drill):
        _check(store, "INFY")
        try:
            return check_exchange.run()
        except (OSError, RuntimeError, TimeoutExpired) as exc:
            raise HTTPException(503, "Drill unavailable or busy. Check the local Python setup.") from exc

    @routes.get("/execution-quality")
    def quality(symbol: str, side: Literal["BUY","SELL"] | None = None):
        _check(store, symbol)
        journal = store.depth
        with transaction(store.engine) as db:
            paper = trades.settlement._paper(db, store)
            version, rates = trades._rates(db)
            e, j = store.events, journal.events
            events = db.execute(select(e.c.command, e.c.receipt, e.c.accepted, e.c.at)
                .where(e.c.account == store.source).order_by(e.c.revision)).mappings().all()
            marks = {}
            lanes = [symbol]+[routing.stream(symbol, v) for v in routing.VENUES]
            for event in db.execute(select(j).where(j.c.account == store.source, j.c.symbol.in_(lanes),
                    j.c.kind != "FLOW").order_by(j.c.seq)).mappings():
                check_event(event)
                body = event["body"]
                for key in body.get("cancelled", []):
                    marks[key] = body["anchor"]
            try:
                result = execution_quality.report(paper, events, symbol, rates, version, marks, side)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return dict(result, symbols=list(SYMS), as_of=store.clock().isoformat())

    return routes
