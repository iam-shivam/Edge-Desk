"""Session-only investigation of settled statement discrepancies."""
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.accounts.identity_store import Denied, Forbidden, USERNAME
from edgedesk.trading.paper_store import Conflict


BASE = "/api/v1/cases"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
CaseID = Annotated[int, Field(gt=0, le=2_147_483_647)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Statement(Body):
    as_of: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    revision: int = Field(ge=0)
    version: int = Field(ge=0)
    csv_text: str = Field(min_length=1, max_length=16384)


class Change(Body):
    case_version: int = Field(ge=1)
    note: str = Field(min_length=5, max_length=200)


class Assignment(Change):
    owner: str = Field(pattern=f"^{USERNAME}$")


class Submission(Statement, Change):
    # Trade cases accept larger files. The settled-statement parser retains its 16 KiB limit.
    csv_text: str = Field(min_length=1, max_length=262144)
    approval_id: CaseID | None = None
    replacement_batch_id: CaseID | None = None


class Review(Change):
    decision: Literal["approve", "return"]


def router(store, token):
    routes = APIRouter(prefix=BASE)

    def respond(request, *args):
        try:
            fn = store.command if args else store.listing
            return dict(fn(request.state.user, *args), csrf=token)
        except Denied as exc:
            raise HTTPException(401, "Sign in again to access cases.") from exc
        except Forbidden as exc:
            raise HTTPException(403, "Your role cannot perform this operation.") from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, "Reconciliation case unavailable.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get("")
    def listing(request: Request):
        return respond(request)

    @routes.post("/import")
    def compare(request: Request, body: Statement, key: Key):
        return respond(request, key, "import", None, body.model_dump())

    @routes.post("/{case_id}/assign")
    def assign(request: Request, case_id: CaseID, body: Assignment, key: Key):
        return respond(request, key, "assign", case_id, body.model_dump())

    @routes.post("/{case_id}/note")
    def note(request: Request, case_id: CaseID, body: Change, key: Key):
        return respond(request, key, "note", case_id, body.model_dump())

    @routes.post("/{case_id}/submit")
    def submit(request: Request, case_id: CaseID, body: Submission, key: Key):
        return respond(request, key, "submit", case_id, body.model_dump(exclude_none=True))

    @routes.post("/{case_id}/review")
    def review(request: Request, case_id: CaseID, body: Review, key: Key):
        return respond(request, key, "review", case_id, body.model_dump())

    @routes.post("/{case_id}/reopen")
    def reopen(request: Request, case_id: CaseID, body: Change, key: Key):
        return respond(request, key, "reopen", case_id, body.model_dump())

    return routes
