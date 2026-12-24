"""Session cookies and protected staff administration for a loopback team workspace."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from edgedesk.accounts.identity_store import Cooldown, Denied, Forbidden, USERNAME
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/auth"
ACCESS, REFRESH = "edge_access", "edge_refresh"
Role = Literal["admin", "risk", "trader", "analyst", "auditor"]
Password = Annotated[SecretStr, Field(min_length=12, max_length=128)]
Current = Annotated[SecretStr, Field(min_length=1, max_length=128)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Login(Input):
    username: Annotated[str, Field(pattern=f"^{USERNAME}$")]
    password: Current


class Register(Login):
    password: Password
    role: Role


class Change(Input):
    current_password: Current
    new_password: Password


class Access(Input):
    role: Role | None = None
    enabled: bool | None = None


class Session(Input):
    id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


def _call(fn, *args):
    try:
        return fn(*args)
    except Cooldown as exc:
        raise HTTPException(429, "Too many failed attempts. Please wait before trying again.",
                            headers={"Retry-After":str(exc.seconds)}) from exc
    except Denied as exc:
        raise HTTPException(401, "Sign-in failed or session expired.") from exc
    except Forbidden as exc:
        raise HTTPException(403, "Current credentials or permissions do not allow this action.") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, "User or session not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _cookie(request, name):
    tag = getattr(request.app.state, "cookie_tag", "")
    return name + "_" + tag if tag else name


def access_cookie(request):
    return request.cookies.get(_cookie(request, ACCESS), "")


def _path(request):
    return getattr(request.app.state, "cookie_prefix", "") + "/"


def _clear(response, request):
    for key in (ACCESS, REFRESH):
        response.delete_cookie(_cookie(request, key), path=_path(request), httponly=True, samesite="strict",
                               secure=request.url.scheme == "https")


def _refresh_cookie(request):
    raw = request.cookies.get(_cookie(request, REFRESH), "")
    expected = request.headers.get("x-edge-session")
    if expected and raw and raw.partition(".")[0] != expected:
        raise HTTPException(401, "Session changed in another tab.")
    return raw


def router(identity, token):
    routes = APIRouter(prefix=BASE)

    @routes.get("/session")
    def session(request: Request):
        if identity is None:
            return dict(mode="personal", csrf=token, user=None, refresh_available=False)
        return dict(mode="team", csrf=token, user=request.state.user,
                    refresh_available=bool(request.cookies.get(_cookie(request, REFRESH))))

    if identity is None:
        return routes

    def signed_in(response, request, grant):
        for key, field in ((ACCESS, "access"), (REFRESH, "refresh")):
            response.set_cookie(_cookie(request, key), grant[field], max_age=grant[field+"_age"], path=_path(request),
                                httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return dict(mode="team", user=grant["user"], csrf=token, refresh_available=True)

    def signed_out(response, request):
        _clear(response, request)
        return dict(mode="team", user=None, csrf=token, refresh_available=False)

    @routes.post("/login")
    def login(request: Request, response: Response, body: Login):
        grant = _call(identity.login, body.username, body.password.get_secret_value())
        return signed_in(response, request, grant)

    @routes.post("/refresh")
    def refresh(request: Request, response: Response, body: Input):
        grant = _call(identity.refresh, _refresh_cookie(request))
        return signed_in(response, request, grant)

    @routes.post("/logout")
    def logout(request: Request, response: Response, body: Input):
        _call(identity.logout, request.state.user, _refresh_cookie(request))
        return signed_out(response, request)

    @routes.post("/password")
    def password(request: Request, response: Response, body: Change):
        _call(identity.password, request.state.user, body.current_password.get_secret_value(),
              body.new_password.get_secret_value())
        return signed_out(response, request)

    @routes.get("/users")
    def users(request: Request):
        return dict(users=_call(identity.list_users, request.state.user))

    @routes.post("/users", status_code=201)
    def register(request: Request, body: Register):
        return dict(user=_call(identity.create, request.state.user, body.username,
                               body.password.get_secret_value(), body.role))

    @routes.post("/users/{user_id}")
    def update(request: Request, user_id: Annotated[int, Field(gt=0, le=2147483647)], body: Access):
        return dict(user=_call(identity.update, request.state.user, user_id, body.role, body.enabled))

    @routes.get("/sessions")
    def sessions(request: Request):
        return dict(sessions=_call(identity.list_sessions, request.state.user))

    @routes.post("/revoke")
    def revoke(request: Request, response: Response, body: Session):
        receipt = _call(identity.revoke, request.state.user, body.id)
        if receipt["current"]:
            _clear(response, request)
        return receipt

    @routes.get("/history")
    def history(request: Request):
        return dict(history=_call(identity.list_history, request.state.user))

    return routes
