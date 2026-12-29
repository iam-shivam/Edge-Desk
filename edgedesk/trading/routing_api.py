"""Multi-venue paper-only commands, read-only venue playback and settlement checks."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from edgedesk.market.research import SYMS
from edgedesk.trading import routing
from edgedesk.trading.algorithm_api import Input, Key
from edgedesk.trading.exchange_api import BASE, Sequence, _check, _review
from edgedesk.trading.paper_store import Conflict, transaction

Venue = Literal["A","B","C"]


class Ticket(Input):
    symbol: str
    side: Literal["BUY","SELL"]
    qty: int = Field(ge=1, le=1_000_000)
    price: int = Field(ge=1, le=100_000_000)
    policy: Literal["COST","BALANCED","SPEED","LIQUIDITY"] = "BALANCED"


class VenueMode(Input):
    symbol: str
    venue_id: Venue
    mode: Literal["OPEN","OFFLINE","STALE","ACK_LOSS"]


def router(hub, trades, token):
    routes = APIRouter(prefix=BASE+"/routing")
    store = hub.store

    @routes.get("")
    def snapshot(symbol: str):
        _check(store, symbol)
        return dict(frame=hub.snapshot(symbol), symbols=list(SYMS), csrf=token)

    def send(cmd, key=None):
        _check(store, cmd["symbol"])
        try:
            result = hub.submit(cmd, key)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if key and not result["accepted"]:
            raise HTTPException(409, result["receipt"]["message"])
        return result

    @routes.post("/preview")
    def preview(body: Ticket):
        return send(dict(body.model_dump(), op="start", kind="LIMIT"))

    @routes.post("")
    def submit(body: Ticket, key: Key):
        return send(dict(body.model_dump(), op="start", kind="LIMIT"), key)

    @routes.post("/mode")
    def mode(body: VenueMode, key: Key):
        return send(dict(body.model_dump(), op="mode"), key)

    @routes.get("/replay")
    def replay(symbol: str, venue_id: Venue, at: Sequence | None = None):
        _check(store, symbol)
        lane = routing.stream(symbol, venue_id)
        with transaction(store.engine, False) as db:
            if store.dialect == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            head, _ = store.depth.head(db, lane)
            try:
                _, frames, stats = store.depth.replay(db, lane, at)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return dict(symbol=symbol, venue=venue_id, frames=frames, head=head, stats=stats)

    @routes.get("/verify")
    def verify(symbol: str):
        _check(store, symbol)
        with transaction(store.engine) as db:
            paper = trades.settlement._paper(db, store)
            checks = {v:_review(db, store.depth, routing.stream(symbol, v), paper)
                      for v in routing.VENUES}
            return dict(symbol=symbol, venues=checks, revision=paper["revision"],
                        ok=all(r["ok"] for r in checks.values()))

    return routes
