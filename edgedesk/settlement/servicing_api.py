"""Session-bound corporate actions and gross paper NAV."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.accounts.identity_store import Denied, Forbidden
from edgedesk.settlement.entitlements import MAX_BYTES
from edgedesk.settlement.posttrade_api import Key
from edgedesk.trading.paper_store import Conflict

ACTIONS = "/api/v1/corporate-actions"
NAV = "/api/v1/nav"
Number = Annotated[int, Field(gt=0, le=2_147_483_647)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Announcements(Body):
    csv_text: str = Field(min_length=1, max_length=MAX_BYTES)


class Decision(Body):
    version: Number
    note: str = Field(min_length=5, max_length=200)


class Amendment(Announcements, Decision):
    pass


class Credit(Decision):
    reported_cash: int = Field(ge=0, le=10**12)
    reported_shares: int = Field(ge=0, le=100_000_000)


class Valuation(Body):
    today: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    revision: int = Field(ge=0)
    version: int = Field(ge=0)
    action_version: int = Field(ge=0)
    snapshot_version: int = Field(ge=0)
    marks: dict[str, int] = Field(max_length=100)


def router(service, nav, token):
    routes = APIRouter()

    def call(request, fn, *args):
        try:
            return dict(fn(request.state.user, *args), csrf=token)
        except Denied as exc:
            raise HTTPException(401, "Sign in to this account again.") from exc
        except (Forbidden, PermissionError) as exc:
            raise HTTPException(403, "This role or decision cannot perform that action.") from exc
        except LookupError as exc:
            raise HTTPException(404, "Record unavailable.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get(ACTIONS)
    def actions(request: Request):
        return call(request, service.listing)

    @routes.post(ACTIONS + "/import")
    def register(request: Request, key: Key, body: Announcements):
        return call(request, service.command, key, "import", None, body.model_dump())

    @routes.post(ACTIONS + "/{item_id}/amend")
    def amend(request: Request, item_id: Number, key: Key, body: Amendment):
        return call(request, service.command, key, "amend", item_id, body.model_dump())

    @routes.post(ACTIONS + "/{item_id}/reconcile")
    def reconcile(request: Request, item_id: Number, key: Key, body: Credit):
        return call(request, service.command, key, "reconcile", item_id, body.model_dump())

    @routes.post(ACTIONS + "/{item_id}/{action}")
    def decide(request: Request, item_id: Number, key: Key, body: Decision,
               action: Literal["freeze", "approve", "process", "return", "cancel"]):
        return call(request, service.command, key, action, item_id, body.model_dump())

    @routes.get(NAV)
    def listing(request: Request):
        return call(request, nav.listing)

    @routes.post(NAV + "/preview")
    def preview(request: Request, key: Key, body: Valuation):
        return call(request, nav.preview, body.model_dump())

    @routes.post(NAV + "/snapshot")
    def snapshot(request: Request, key: Key, body: Valuation):
        return call(request, nav.save, key, body.model_dump())

    @routes.get(NAV + "/snapshots/{snapshot_id}")
    def detail(request: Request, snapshot_id: Number):
        return call(request, nav.detail, snapshot_id)

    return routes
