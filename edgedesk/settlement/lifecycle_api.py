"""Owner-scoped, paper-only trade lifecycle. No client-supplied financial events."""
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.settlement import lifecycle_store, lifecycle_worker
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/paper/lifecycle"
EPOCH = "^[a-f0-9]{32}$"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["interrupt", "reject", "resume", "rebuild"]
    epoch: Annotated[str, Field(pattern=EPOCH)]
    expected: Annotated[int, Field(ge=0, le=10**12)]


def router(worker, enabled, token):
    routes = APIRouter(prefix=BASE)

    def invoke(request, epoch, command=None, key=None):
        if not enabled:
            raise HTTPException(403, "Trade lifecycle requires the paper demo source.")
        principal = request.state.user
        owner = str(principal["id"]) if principal else "personal"
        try:
            data = lifecycle_store.run(worker.engine, worker.account, owner, epoch, command, key)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (SQLAlchemyError, *lifecycle_worker.INVALID) as exc:
            raise HTTPException(503, "Cannot verify lifecycle history. Check the paper source and recovery logs.") from exc
        return dict(**data, csrf=token, worker=bool(worker.thread and worker.thread.is_alive()))

    @routes.get("")
    def read(request: Request, epoch: Annotated[str, Query(pattern=EPOCH)] | None = None):
        return invoke(request, epoch)

    @routes.post("")
    def post(request: Request, command: Control, key: Key):
        return invoke(request, command.epoch, command.model_dump(), key)

    return routes
