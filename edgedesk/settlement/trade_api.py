"""Paper-only comparison, versioned fee settings and import history."""
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.accounts.identity_store import Denied, Forbidden
from edgedesk.settlement.trade_match import MAX_BYTES
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/trades"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    settings: dict[str, int] = Field(min_length=8, max_length=8)
    settings_version: int = Field(ge=0)
    trade_date: Day | None = None


class Tradebook(Schedule):
    trade_date: Day
    revision: int = Field(ge=0)
    version: int = Field(ge=0)
    csv_text: str = Field(min_length=1, max_length=MAX_BYTES)


def router(store, worker, token):
    routes = APIRouter(prefix=BASE)

    def respond(request, fn, *args):
        try:
            return dict(fn(request.state.user, *args), csrf=token)
        except Denied as exc:
            raise HTTPException(401, "Sign in again to access trades.") from exc
        except Forbidden as exc:
            raise HTTPException(403, "This operation requires a different role.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, "Trade batch unavailable.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get("")
    def listing(request: Request, trade_date: Day | None = None):
        return respond(request, store.listing, trade_date)

    @routes.get("/batches/{batch_id}")
    def detail(request: Request, batch_id: Annotated[int, Field(gt=0, le=2_147_483_647)]):
        return respond(request, store.detail, batch_id)

    @routes.post("/settings")
    def settings(request: Request, body: Schedule, key: Key):
        return respond(request, store.command, key, "settings", body.model_dump(exclude_none=True))

    @routes.post("/preview")
    def preview(request: Request, body: Tradebook, key: Key):
        return respond(request, store.preview, body.model_dump())

    @routes.post("/import")
    def compare(request: Request, response: Response, body: Tradebook, key: Key):
        result = respond(request, store.command, key, "import", body.model_dump())
        if result["status"] == "queued":
            response.status_code = 202
            worker.ready.set()
        return result

    return routes
