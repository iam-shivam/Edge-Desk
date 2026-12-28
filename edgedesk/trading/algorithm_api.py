"""Paper scheduling, parent TCA and isolated what-if comparisons."""
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from edgedesk.market.research import SYMS
from edgedesk.trading import execution_quality, parent_costs, schedule_worker
from edgedesk.trading.exchange_api import BASE, _check
from edgedesk.trading.paper_store import transaction

Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Schedule(Input):
    symbol: str
    side: Literal["BUY", "SELL"]
    strategy: Literal["TWAP", "VWAP", "POV", "ICEBERG", "ADAPTIVE"]
    price: int = Field(ge=1, le=100_000_000)
    qty: int = Field(ge=1, le=1_000_000)
    slots: int = Field(ge=2, le=60)
    interval: int = Field(ge=1, le=3600)
    participation: int = Field(default=20, ge=1, le=100)
    clip: int = Field(default=2, ge=1, le=1_000_000)


class Scenario(Schedule):
    path: Literal["FLAT", "RISE", "FALL"] = "FLAT"


class Control(Input):
    op: Literal["pause", "resume", "cancel"]
    parent_id: int = Field(ge=1, le=2_147_483_647)


def router(venue, trades, token):
    routes = APIRouter(prefix=BASE + "/algorithms")
    store = venue.store

    def submit(key, cmd):
        _check(store, cmd.get("symbol", "INFY"))
        try:
            result = venue.schedule(key, cmd)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not result["accepted"]:
            raise HTTPException(409, result["receipt"]["message"])
        return result

    @routes.post("")
    def start(body: Schedule, key: Key):
        return submit(key, dict(body.model_dump(), op="start", kind="LIMIT"))

    @routes.post("/control")
    def control(body: Control, key: Key):
        return submit(key, body.model_dump())

    @routes.get("")
    def report(symbol: str, since: int | None = None, settings: int | None = None):
        _check(store, symbol)
        # Idle dashboard polls need neither a write lock nor a full financial replay.
        if since is not None and settings is not None:
            with transaction(store.engine, False) as db:
                accounts = store.accounts.c
                revision = db.scalar(select(accounts.revision).where(accounts.account == store.source))
                if revision == since and trades._rates(db)[0] == settings:
                    return dict(unchanged=True, symbol=symbol)
        with transaction(store.engine) as db:
            paper = trades.settlement._paper(db, store)
            version, rates = trades._rates(db)
            view = paper["view"]
            e = store.events
            times = db.execute(select(e.c.at).where(e.c.account == store.source)
                               .order_by(e.c.revision)).mappings().all()
            try:
                fills = execution_quality.allocations(paper, times, rates)
                parents = [parent_costs.analyze(p, fills) for p in view["orders"]
                           if p.get("venue") == "algo" and p["symbol"] == symbol]
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            held = next((r["available"] for r in view["positions"] if r["symbol"] == symbol), 0)
            return dict(parents=parents, symbol=symbol, symbols=list(SYMS), csrf=token,
                        revision=paper["revision"], settings_version=version, shares=held,
                        available=view["summary"]["available"], halted=view["halted"],
                        max_order=view["limits"]["max_order"], anchor=view["quotes"][symbol]["price"],
                        as_of=store.clock().isoformat(), simulated=True)

    @routes.post("/benchmark")
    def compare(body: Scenario):
        _check(store, body.symbol)
        with venue.lock, transaction(store.engine) as db:
            row = store._row(db, True)
            cursor = venue._current(db, row, body.symbol)
            weights, label = schedule_worker.profile(db, store.depth, body.symbol, body.slots)
            version, rates = trades._rates(db)
            market = cursor.state["market"]
        cmd = dict(body.model_dump(exclude={"path"}), kind="LIMIT")
        try:
            return parent_costs.benchmark(cmd, market, weights, label, rates, version,
                                          store.clock().date().isoformat(), body.path)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    return routes
