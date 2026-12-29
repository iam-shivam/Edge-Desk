"""Paper-only HTTP surface. The client never supplies quotes or review identity."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field

from edgedesk.operations.observability import actor
from edgedesk.trading.algorithm_api import Input, Key
from edgedesk.trading.exchange_api import BASE, _check
from edgedesk.trading.paper_store import Conflict
from edgedesk.trading.routing_api import Ticket


class Study(Ticket):
    scenario: Literal["NORMAL", "THIN", "WIDE", "VOLATILE", "CRASH", "OUTAGE"]
    seed: int = Field(ge=0, le=2**31-1)
    slots: int = Field(default=6, ge=2, le=12)
    trials: int = Field(default=50, ge=10, le=250)
    retention: int = Field(default=65, ge=0, le=95)
    participation: int = Field(default=20, ge=1, le=100)


class Review(Input):
    case_id: str = Field(pattern=r"^v[0-9]+-[0-9]+-[A-Z_]+$", max_length=64)
    version: int = Field(ge=0, le=1000)
    status: Literal["REVIEW", "ESCALATED", "DISMISSED", "CLOSED"]
    note: str = Field(min_length=5, max_length=500)


class Thresholds(Input):
    cutoff: int = Field(ge=45, le=85)
    rejections: int = Field(ge=3, le=20)
    fast_seconds: int = Field(ge=1, le=30)
    volume_multiple: int = Field(ge=2, le=15)


class Decision(Input):
    version: int = Field(ge=1, le=2_147_483_647)
    op: Literal["approve", "reject"]
    note: str = Field(min_length=5, max_length=500)


class Proposal(Input):
    version: int = Field(ge=1, le=2_147_483_647)
    op: Literal["propose"]
    note: str = Field(min_length=5, max_length=500)
    config: Thresholds


def router(service, token):
    routes = APIRouter(prefix=BASE)

    def send(fn, body, key):
        try:
            return fn(body.model_dump(), key, actor() or "personal")
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get("/liquidity")
    def history(symbol: str, run: str | None = Query(default=None, pattern=r"^[0-9a-f]{32}$")):
        _check(service.book, symbol)
        try:
            return dict(service.history(symbol, run), csrf=token, simulated=True)
        except KeyError as exc:
            raise HTTPException(404, "Experiment unavailable.") from exc

    @routes.post("/liquidity", status_code=202)
    def submit(body: Study, key: Key):
        _check(service.book, body.symbol)
        return send(service.enqueue, body, key)

    @routes.get("/surveillance")
    def signals(status: Literal["OPEN", "REVIEW", "ESCALATED", "DISMISSED", "CLOSED"] | None = None,
                offset: int = Query(default=0, ge=0, le=10_000_000)):
        return dict(service.inbox(status, offset), csrf=token, simulated=True)

    @routes.post("/surveillance/review")
    def review(body: Review, key: Key):
        return send(service.review, body, key)

    @routes.get("/surveillance/model")
    def model():
        return dict(service.monitor.report(), csrf=token, simulated=True)

    @routes.get("/surveillance/audit")
    def audit():
        try:
            return service.monitor.audit()
        except ValueError as exc:
            raise HTTPException(409, "Verification failed. Inspect the checkpoint and paper ledger.") from exc

    @routes.post("/surveillance/policy")
    def policy(body: Proposal | Decision, key: Key, request: Request):
        def decide(cmd, intent, username):
            return service.monitor.govern(cmd, intent, username, team=request.app.state.team)
        return send(decide, body, key)

    return routes
