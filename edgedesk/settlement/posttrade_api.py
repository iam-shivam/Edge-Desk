"""Local post-trade endpoints. The host enforces same-origin and CSRF checks."""
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.trading.paper_store import Conflict


BASE = "/api/v1/posttrade"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
Ratio = Annotated[int, Field(ge=1, le=10000)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=0)
    revision: int = Field(ge=0)
    as_of: Day


class Calendar(Request):
    holidays: list[Day] = Field(max_length=100)


class Statement(Request):
    csv_text: str = Field(min_length=1, max_length=16384)


class Adjustment(Request):
    amount: int = Field(ge=-100_000_000, le=100_000_000)
    reason: str = Field(min_length=5, max_length=160)


class Action(Request):
    symbol: str = Field(pattern=r"^[A-Z0-9][A-Z0-9&.-]{0,29}$")
    kind: Literal["DIVIDEND", "SPLIT", "BONUS"]
    amount: int | None = Field(default=None, ge=1, le=100_000_000)
    numerator: Ratio | None = None
    denominator: Ratio | None = None


def router(store, paper_store, token):
    routes = APIRouter(prefix=BASE)

    def respond(fn, *args):
        try:
            return dict(fn(paper_store, *args), csrf=token)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get("")
    def get_report(as_of: str | None = None):
        return respond(store.read, as_of)

    @routes.post("/settle")
    def settle(body: Request, key: Key):
        return respond(store.submit, key, "settle", body.model_dump())

    @routes.post("/statement")
    def statement(body: Statement, key: Key):
        return respond(store.submit, key, "statement", body.model_dump())

    @routes.post("/audit")
    def audit(body: Request, key: Key):
        return respond(store.submit, key, "audit", body.model_dump())

    @routes.post("/adjust")
    def adjust(body: Adjustment, key: Key):
        return respond(store.submit, key, "adjust", body.model_dump())

    @routes.post("/calendar")
    def calendar(body: Calendar, key: Key):
        return respond(store.submit, key, "calendar", body.model_dump())

    @routes.post("/action")
    def action(body: Action, key: Key):
        return respond(store.submit, key, "action", body.model_dump(exclude_none=True))

    return routes
