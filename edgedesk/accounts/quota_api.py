"""Usage management stays available when team workload calls are throttled."""
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.trading.paper_store import Conflict
from edgedesk.accounts.quota_store import MAXIMUM


BASE = "/api/v1/usage"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    credential_rpm: int = Field(ge=1, le=MAXIMUM["credential_rpm"])
    account_rpm: int = Field(ge=1, le=MAXIMUM["account_rpm"])
    daily_jobs: int = Field(ge=1, le=MAXIMUM["daily_jobs"])
    active_jobs: int = Field(ge=1, le=MAXIMUM["active_jobs"])


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    version: int = Field(ge=0, le=2**63-1)
    limits: Limits
    reason: str = Field(min_length=5, max_length=200)


def router(store):
    routes = APIRouter(prefix=BASE)

    def respond(request, fn, *args):
        user = getattr(request.state,"user",None)
        if not user:
            raise HTTPException(401,"Sign in to this team workspace.")
        try:
            return fn(user,*args)
        except PermissionError as exc:
            raise HTTPException(403,str(exc)) from exc
        except Conflict as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

    @routes.get("")
    def usage(request: Request):
        return respond(request, store.overview)

    @routes.post("/limits")
    def configure(request: Request, body: Edit, key: Key):
        return respond(request, store.update, key, body.version, body.limits.model_dump(), body.reason)

    return routes
