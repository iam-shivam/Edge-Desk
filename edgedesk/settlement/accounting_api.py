"""Owner and session scoped paper history. All dates use the simulator's IST calendar."""
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.settlement import accounting_journal, accounting_store, lifecycle_worker
from edgedesk.settlement.lifecycle_api import EPOCH, Key
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/paper/accounting"
DAY = r"^\d{4}-\d{2}-\d{2}$"


class Freeze(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    epoch: Annotated[str, Field(pattern=EPOCH)]
    day: Annotated[str, Field(pattern=DAY)]
    expected: Annotated[int, Field(gt=0, le=10**12)]

    @field_validator("day")
    @classmethod
    def calendar_day(cls, value):
        datetime.strptime(value, "%Y-%m-%d")
        return value


def router(worker, enabled, token):
    routes = APIRouter(prefix=BASE)

    def invoke(request, **kwargs):
        if not enabled:
            raise HTTPException(403, "Financial history requires a paper demo account.")
        principal = request.state.user
        owner = str(principal["id"]) if principal else "personal"
        try:
            data = accounting_store.run(worker.engine, worker.account, owner, **kwargs)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (SQLAlchemyError, *lifecycle_worker.INVALID) as exc:
            raise HTTPException(503, "Cannot verify the financial book. Review its source and backup.") from exc
        return dict(**data, csrf=token, worker=bool(worker.thread and worker.thread.is_alive()))

    @routes.get("")
    def read(request: Request, epoch: Annotated[str, Query(pattern=EPOCH)] | None = None,
             day: Annotated[str, Query(pattern=DAY)] | None = None,
             through: Annotated[int, Query(ge=0, le=10**12)] | None = None,
             known_at: AwareDatetime | None = None):
        if known_at is not None and through is not None:
            raise HTTPException(422, "Choose either a known time or a transaction.")
        if day:
            try:
                datetime.strptime(day, "%Y-%m-%d")
            except ValueError as exc:
                raise HTTPException(422, "Use an IST calendar date.") from exc
        return invoke(request, epoch=epoch, day=day, through=through,
                      known=accounting_journal.utc(known_at) if known_at else None)

    @routes.post("")
    def save(request: Request, body: Freeze, key: Key):
        return invoke(request, key=key, **body.model_dump())

    return routes
