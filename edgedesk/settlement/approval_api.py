"""Team mode approval requests. The host authenticates sessions and checks CSRF."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from edgedesk.settlement import posttrade_api
from edgedesk.settlement.approval_store import Denied, Missing
from edgedesk.trading.paper_store import Conflict


BASE = "/api/v1/approvals"
Key = posttrade_api.Key
Revision = Annotated[int, Field(ge=0, le=2**63-1)]
Number = Annotated[int, Path(ge=1, le=2**63-1)]
Operation = Literal["adjust", "action", "calendar", "settle", "limits", "margin"]


class Command(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Proposal(Command):
    operation: Operation
    payload: dict
    revision: Revision | None = None
    version: Revision | None = None

    def normalized(self):
        if self.operation == "margin":
            from edgedesk.risk.margin_api import Haircut, Transfer
            model = Haircut if self.payload.get("action") == "haircut" else Transfer
            try:
                data = model.model_validate(self.payload).model_dump()
            except ValidationError as exc:
                raise HTTPException(422, "Check the proposed collateral change.") from exc
            if self.revision != data["expected"] or self.version is not None:
                raise HTTPException(422, "Use the reviewed margin revision.")
            return dict(operation="margin", payload=data, revision=self.revision, version=None)
        if self.operation == "limits":
            if self.revision is None:
                raise HTTPException(422, "Include the reviewed paper revision.")
            # The store validates the exact field set and runs the paper OMS
            # limits validator under the same lock as the proposed snapshot.
            return dict(operation=self.operation, payload=self.payload, revision=self.revision, version=None)
        model = {"adjust":posttrade_api.Adjustment, "action":posttrade_api.Action,
                 "settle":posttrade_api.Request, "calendar":posttrade_api.Calendar,
                 }[self.operation]
        try:
            data = model.model_validate(self.payload).model_dump(exclude_none=True)
        except ValidationError as exc:
            field = ".".join(map(str, exc.errors()[0]["loc"]))
            raise HTTPException(422, "Invalid or missing proposal field " + field) from exc
        revision, version = data["revision"], data["version"]
        if ((self.revision is not None and self.revision != revision)
                or (self.version is not None and self.version != version)):
            raise HTTPException(422, "The reviewed revisions differ from the proposed payload.")
        return dict(operation=self.operation, payload=data, revision=revision, version=version)


class Decision(Command):
    note: str = Field(default="", max_length=240)


def router(approvals, paper_store, settlement, identity):
    routes = APIRouter(prefix=BASE)

    def call(request, fn, *args):
        user = getattr(request.state, "user", None)
        if identity is None or not user:
            raise HTTPException(403, "A signed-in team account is required.")
        try:
            return fn(paper_store, settlement, identity, user["id"], *args)
        except Denied as exc:
            raise HTTPException(403, str(exc)) from exc
        except Missing as exc:
            raise HTTPException(404, str(exc)) from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get("")
    def recent(request: Request):
        return call(request, approvals.listing)

    @routes.post("")
    def propose(request: Request, body: Proposal, key: Key):
        return call(request, approvals.propose, key, body.normalized())

    @routes.post("/{proposal_id}/approve")
    def approve(request: Request, proposal_id: Number, body: Decision, key: Key):
        return call(request, approvals.decide, key, proposal_id, "approve", body.note)

    @routes.post("/{proposal_id}/reject")
    def reject(request: Request, proposal_id: Number, body: Decision, key: Key):
        return call(request, approvals.decide, key, proposal_id, "reject", body.note)

    @routes.post("/{proposal_id}/cancel")
    def cancel(request: Request, proposal_id: Number, body: Decision, key: Key):
        return call(request, approvals.decide, key, proposal_id, "cancel", body.note)

    return routes
