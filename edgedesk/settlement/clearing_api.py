"""Strict, paper-only commands. Clients never supply fills, accounts or balances."""
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.settlement import clearing_store
from edgedesk.settlement.clearing import Inconsistent
from edgedesk.trading.fix_store import Damaged

Epoch = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
Day = Annotated[str, Field(pattern="^20[0-9]{2}-[0-9]{2}-[0-9]{2}$")]
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    epoch: Epoch
    expected: Annotated[int, Field(ge=0)]
    archived: bool = False


class Calendar(Command):
    action: Literal["calendar"]
    holidays: Annotated[list[Day], Field(max_length=128)]


class Lock(Command):
    action: Literal["lock"]
    due: Day


class Batch(Command):
    batch: Annotated[int, Field(gt=0)]
    day: Day


class Delivery(Batch):
    action: Literal["deliver"]
    percent: Annotated[int, Field(ge=1, le=100)]


class Failure(Batch):
    action: Literal["fail"]
    reason: Literal["Cash unavailable", "Securities unavailable", "Settlement outage"]


Instruction = Annotated[Calendar | Lock | Delivery | Failure, Field(discriminator="action")]


def router(engine, account, scope, token):
    routes = APIRouter(prefix="/clearing")

    def invoke(request, epoch, body=None, key=None, preview=False):
        owner = scope(request)
        try:
            result = clearing_store.run(engine, account, owner, epoch,
                                        body.model_dump() if body else None, key, preview)
        except (Damaged, Inconsistent, SQLAlchemyError) as exc:
            raise HTTPException(503, "Cannot verify paper clearing. Check the FIX feed and saved book.") from exc
        except clearing_store.Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return dict(csrf=token, **result)

    @routes.get("")
    def read(request: Request, epoch: Annotated[str, Query(pattern="^[a-f0-9]{32}$")] | None = None):
        return invoke(request, epoch)

    @routes.post("/preview")
    def preview(request: Request, body: Instruction, key: Key):
        return invoke(request, body.epoch, body, key, True)

    @routes.post("")
    def commit(request: Request, body: Instruction, key: Key):
        return invoke(request, body.epoch, body, key)

    return routes
