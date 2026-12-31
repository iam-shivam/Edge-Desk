"""Per-user, in-memory paper FIX sessions. No broker configuration or account writes."""
import asyncio
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.trading import fix_gateway as gateway, fix_wire as wire
from edgedesk.trading.fix_broker import money

BASE = "/api/v1/paper/fix"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Qty = Annotated[int, Field(ge=1, le=999999)]
Client = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")]
IDLE = 30 * 60


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Command(StrictBody):
    session: Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
    expected: Annotated[int, Field(ge=1, le=gateway.MAX_MESSAGES + 1)]


class Control(Command):
    action: Literal["logon", "ping", "logout", "reset"]


class Flow(Command):
    action: Literal["flow"]
    symbol: Literal["INFY", "RELIANCE", "TCS"]
    side: Literal["1", "2"]
    qty: Qty


class Order(Command):
    action: Literal["new", "replace"]
    symbol: Literal["INFY", "RELIANCE", "TCS"]
    side: Literal["1", "2"]
    qty: Qty
    kind: Literal["1", "2"]
    tif: Literal["1", "3", "4"]
    price: Annotated[int, Field(gt=0, le=100000000)] | None = None
    original: Client | None = None


class Inquiry(Command):
    action: Literal["status", "cancel"]
    original: Client


Ticket = Annotated[Control | Flow | Order | Inquiry, Field(discriminator="action")]


def message(session, cmd):
    """Build an initiator frame only from validated input and server-owned IDs."""
    if cmd.action == "logon":
        return "A", {98: 0, 108: 30}
    client = f"C{session.incoming:05d}"
    if cmd.action == "ping":
        return "1", {112: client}
    if cmd.action == "logout":
        return "5", {}
    if cmd.action == "flow":
        return "U1", {11: client, 55: cmd.symbol, 54: cmd.side, 38: cmd.qty}
    if cmd.action in ("status", "cancel"):
        order = session.broker.orders.get(cmd.original)
        if not order:
            raise HTTPException(409, "Refresh this simulation and choose a current order.")
        if cmd.action == "status":
            return "H", {11: cmd.original, 55: order["symbol"], 54: order["side"]}
        return "F", {41: cmd.original, 11: client, 55: order["symbol"], 54: order["side"],
                     60: wire.utc(), 38: order["qty"]}
    if (cmd.action == "replace") != bool(cmd.original) or (cmd.kind == "2") != (cmd.price is not None):
        raise HTTPException(422, "Check the original order ID and limit price.")
    tags = {11: client}
    if cmd.original:
        tags[41] = cmd.original
    tags.update({55: cmd.symbol, 54: cmd.side, 60: wire.utc(), 38: cmd.qty, 40: cmd.kind})
    if cmd.price is not None:
        tags[44] = money(cmd.price)
    tags[59] = cmd.tif
    return "G" if cmd.original else "D", tags


class Desk:
    def __init__(self):
        self.reset()

    def reset(self):
        self.id = uuid4().hex
        self.session = gateway.Session()
        self.seen = {}
        self.touched = monotonic()

    def act(self, cmd, key):
        payload = cmd.model_dump()
        if key in self.seen:
            if payload != self.seen[key]:
                raise HTTPException(409, "Use a different idempotency key for a different action.")
            return True
        if cmd.session != self.id or cmd.expected != self.session.incoming:
            raise HTTPException(409, "Simulation changed or expired. Refresh before continuing.")
        if cmd.action == "reset":
            self.reset()
        else:
            required = "NEW" if cmd.action == "logon" else "ACTIVE"
            if self.session.stage != required:
                raise HTTPException(409, "Check the session state before sending this message.")
            kind, fields = message(self.session, cmd)
            self.session.receive(wire.encode(kind, self.session.incoming, fields))
        self.seen[key] = payload
        return False


def router(token, enabled):
    routes = APIRouter(prefix=BASE)
    # One registry per FastAPI app (including each workspace sub-app).
    desks = {}
    lock = Lock()
    testing = Lock()

    def scope(request):
        if not enabled:
            raise HTTPException(403, "Start the simulator with the demo source.")
        principal = request.state.user
        return principal["id"] if principal else "personal"

    def result(request, body=None, key=None):
        owner = scope(request)
        with lock:
            tick = monotonic()
            for user in list(desks):
                if tick - desks[user].touched >= IDLE:
                    del desks[user]
            if owner not in desks:
                if len(desks) >= 32:
                    raise HTTPException(429, "All simulated sessions are in use. Try again later.")
                desks[owner] = Desk()
            desk = desks[owner]
            desk.touched = tick
            replayed = desk.act(body, key) if body else False
            return dict(mode="paper", session=desk.id, csrf=token, replayed=replayed, **desk.session.snapshot())

    @routes.get("")
    def read(request: Request):
        return result(request)

    @routes.post("")
    def submit(request: Request, body: Ticket, key: Key):
        return result(request, body, key)

    @routes.post("/probe")
    async def probe(request: Request, body: StrictBody, key: Key):
        scope(request)
        if not testing.acquire(blocking=False):
            raise HTTPException(409, "A loopback test is already running.")
        try:
            replies = await asyncio.wait_for(gateway.demo(verbose=False), timeout=15)
            return dict(ok=True, mode="paper", transport="loopback", replies=replies,
                        fills=[int(m[32]) for m in replies if m.get(150) == "F"],
                        cancelled=int(replies[5][38])-int(replies[5][14]))
        except (OSError, RuntimeError, ValueError, KeyError, asyncio.IncompleteReadError) as exc:
            raise HTTPException(503, "Local FIX test failed. Check loopback availability.") from exc
        finally:
            testing.release()

    return routes
