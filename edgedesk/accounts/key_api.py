"""Session-only management of short-lived read credentials for a team workspace."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.accounts.api_keys import DEFAULT_DAYS, MAX_DAYS
from edgedesk.accounts.identity_store import Denied, Forbidden
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/keys"
KeyID = Annotated[int, Field(gt=0, le=2147483647)]
Scope = Literal["market", "paper", "research", "risk", "operations", "metrics"]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Issue(Input):
    label: str = Field(min_length=1, max_length=60)
    scopes: list[Scope] = Field(min_length=1, max_length=6)
    expires_days: int = Field(default=DEFAULT_DAYS, ge=1, le=MAX_DAYS)


def _call(request, action, *args):
    try:
        return action(request.state.user, *args)
    except Denied as exc:
        raise HTTPException(401, "Sign in to manage API keys.") from exc
    except Forbidden as exc:
        raise HTTPException(403, "This account cannot perform that key operation.") from exc
    except LookupError as exc:
        raise HTTPException(404, "API key not found.") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def router(keys, token):
    routes = APIRouter(prefix=BASE)

    @routes.get("")
    def listing(request: Request):
        return dict(_call(request, keys.listing), csrf=token)

    @routes.post("", status_code=201)
    def issue(request: Request, body: Issue):
        return _call(request, keys.create, body.label, body.scopes, body.expires_days)

    @routes.post("/{key_id}/rotate", status_code=201)
    def rotate(request: Request, key_id: KeyID, body: Input):
        return _call(request, keys.rotate, key_id)

    @routes.post("/{key_id}/revoke")
    def revoke(request: Request, key_id: KeyID, body: Input):
        return _call(request, keys.revoke, key_id)

    return routes
