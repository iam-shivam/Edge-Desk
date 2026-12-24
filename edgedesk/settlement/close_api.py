"""Session-only controls for account-level paper audit scheduling."""
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from edgedesk.accounts.identity_store import Denied, Forbidden
from edgedesk.trading.paper_store import Conflict
from edgedesk.accounts.team_access import CONTROL
from edgedesk.accounts.tenant_directory import HOME

BASE = "/api/v1/daily-close"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    version: int = Field(ge=0, le=2**63-1)
    reason: str = Field(min_length=5, max_length=200)


class Policy(Change):
    enabled: bool


class Retry(Change):
    date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def router(service, supervisor, target, token):
    routes = APIRouter(prefix=BASE)

    def view(request, state):
        user = request.state.user
        role = user["role"] if user else None
        admin = role == "admin" and target == HOME
        return dict(state, csrf=token, can_manage=not request.app.state.team or role in CONTROL,
                    **supervisor.describe(include_accounts=admin))

    @routes.get("")
    async def get_close(request: Request):
        return view(request, await run_in_threadpool(service.overview))

    async def apply(request, fn, *args):
        try:
            result = await run_in_threadpool(fn, request.state.user, *args)
        except (Denied, Forbidden, PermissionError) as exc:
            raise HTTPException(403, "A current administrator or risk session is required.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, "Daily close job unavailable.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        supervisor.record(target, result)
        supervisor.wake()
        return view(request, result)

    @routes.post("/policy")
    async def policy(request: Request, body: Policy, key: Key):
        return await apply(request, service.configure, key, body.version, body.enabled, body.reason)

    @routes.post("/retry")
    async def retry(request: Request, body: Retry, key: Key):
        return await apply(request, service.retry, key, body.date, body.version, body.reason)

    return routes
