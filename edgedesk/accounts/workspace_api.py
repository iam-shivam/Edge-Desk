"""Route each team URL to an independent FastAPI application and worker set."""
import asyncio
from dataclasses import dataclass, field
import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from edgedesk.accounts.identity_store import Denied, Forbidden, USERNAME
from edgedesk.trading.paper_store import Conflict
from edgedesk.accounts.tenant_directory import HOME

BASE = "/api/v1/workspaces"
SLUG = r"[a-z][a-z0-9_]{0,23}"
MOUNT = re.compile(fr"^/w/({SLUG})/({SLUG})(/.*)$")
Slug = Annotated[str, Field(pattern=f"^{SLUG}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    org: Slug


class NewOrganization(Input):
    name: str = Field(min_length=2, max_length=64)
    username: str = Field(pattern=f"^{USERNAME}$")
    password: SecretStr = Field(min_length=12, max_length=128)


class NewAccount(NewOrganization):
    account: Slug


class Status(Input):
    account: Slug | None = None
    enabled: bool


@dataclass
class Runtime:
    app: object
    lifespan: object
    accepting: bool = True
    users: int = 0
    idle: asyncio.Event = field(default_factory=asyncio.Event)

    async def close(self):
        self.accepting = False
        # Drain in-flight HTTP commands. Socket loops check the admission flag.
        self.app.state.accepting = False
        if self.users:
            await self.idle.wait()
        await self.lifespan.__aexit__(None, None, None)


class Hub:
    """Single-process routing. A suspended account drops its session signing key."""
    def __init__(self, directory, factory):
        self.directory, self.factory = directory, factory
        self.live = {}
        self.lock = asyncio.Lock()
        self.management = asyncio.Lock()
        # Alembic uses a process-local migration context during upgrade.
        self.startup = asyncio.Lock()
        self.closed = False

    async def acquire(self, target):
        async with self.lock:
            if self.closed:
                return None
            current = self.live.get(target)
            if current is None:
                slot = await run_in_threadpool(self.directory.lookup, *target)
                if not slot:
                    return None
                book = await run_in_threadpool(self.directory.open_book, slot)
                try:
                    app = await run_in_threadpool(self.factory, book, target, slot)
                    life = app.router.lifespan_context(app)
                    async with self.startup:
                        await life.__aenter__()
                except BaseException:
                    await run_in_threadpool(book.engine.dispose)
                    raise
                current = self.live[target] = Runtime(app, life)
            if not current.accepting:
                return None
            current.idle.clear()
            current.users += 1
            return current

    async def add(self, *args):
        async with self.startup:
            await run_in_threadpool(self.directory.add, *args)
        self.supervisor.wake()

    async def status(self, principal, org, account, enabled):
        # Resume must wait for shutdown, but unrelated accounts can keep working.
        async with self.supervisor.gate(org), self.management:
            async with self.lock:
                await run_in_threadpool(self.directory.status, principal, org, account, enabled)
                if enabled:
                    self.supervisor.changed(org, account, True)
                    return
                targets = [k for k in self.live if k[0] == org and account in (None, k[1])]
                retiring = [self.live.pop(k) for k in targets]
                for runtime in retiring:
                    runtime.accepting = runtime.app.state.accepting = False
            await asyncio.gather(*(r.close() for r in retiring))
            self.supervisor.changed(org, account, False)

    async def close(self):
        async with self.lock:
            self.closed = True
            await asyncio.gather(*(r.close() for r in self.live.values()))
            self.live.clear()


class Routes:
    """Dispatch before parent telemetry or authentication. Only known slugs resolve."""
    def __init__(self, app, hub, local_host):
        self.app, self.hub, self.local_host = app, hub, local_host

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] not in ("http", "websocket") or not path.startswith("/w/"):
            return await self.app(scope, receive, send)
        match = MOUNT.fullmatch(path)
        headers = dict(scope["headers"])
        host = headers.get(b"host", b"").decode("latin1").lower()
        permitted = (self.local_host(host) and
                     headers.get(b"sec-fetch-site") in (None, b"same-origin", b"none"))
        runtime = None
        code = 404
        if permitted and match:
            try:
                runtime = await self.hub.acquire(match.group(1, 2))
            except (LookupError, SQLAlchemyError, ValueError):
                code = 503
        if runtime is None:
            if scope["type"] == "websocket":
                return await send({"type":"websocket.close","code":1008})
            response = JSONResponse({"detail":"Account unavailable. Return to the home workspace."},
                                    status_code=code, headers={"Cache-Control":"no-store"})
            return await response(scope, receive, send)
        try:
            local = match[3]
            child = dict(scope, path=local, raw_path=local.encode("utf8"), root_path="", state={})
            await runtime.app(child, receive, send)
        finally:
            runtime.users -= 1
            if not runtime.users:
                runtime.idle.set()


def router(hub, current, csrf):
    routes = APIRouter(prefix=BASE)

    def directory(request):
        manage = current == HOME and request.state.user["role"] == "admin"
        return dict(hub.directory.describe(current, manage), csrf=csrf)

    @routes.get("")
    def workspaces(request: Request):
        return directory(request)

    if current != HOME:
        return routes

    async def change(request, body, status=False):
        principal = request.state.user
        try:
            if status:
                await hub.status(principal, body.org, body.account, body.enabled)
            else:
                await hub.add(principal, body.org, getattr(body, "account", None),
                              body.name, body.username, body.password.get_secret_value())
            return await run_in_threadpool(directory, request)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, "Workspace unavailable.") from exc
        except (Denied, Forbidden) as exc:
            raise HTTPException(403, "A current home administrator session is required.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.post("/organizations", status_code=201)
    async def create_org(request: Request, body: NewOrganization):
        return await change(request, body)

    @routes.post("/accounts", status_code=201)
    async def create_account(request: Request, body: NewAccount):
        return await change(request, body)

    @routes.post("/status")
    async def status(request: Request, body: Status):
        return await change(request, body, True)

    return routes
