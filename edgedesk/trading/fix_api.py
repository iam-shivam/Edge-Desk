"""Per-user, durable paper FIX sessions. No broker configuration or account writes."""
import asyncio
from threading import Lock
from time import time
from typing import Annotated, Literal
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
from fastapi import APIRouter, Header, HTTPException, Request, Query, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.settlement import clearing_api, clearing_store
from edgedesk.trading import fix_gateway as gateway, fix_wire as wire
from edgedesk.trading.fix_store import Damaged, Store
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


Execution = Annotated[str, Field(pattern="^E[0-9]{6}$")]
Price = Annotated[int, Field(gt=0, le=100000000, multiple_of=5)]


class Correct(Command):
    action: Literal["correct"]
    execution: Execution
    qty: Qty
    price: Price
    reason: Literal["Price error", "Quantity error", "Booking error"]


class Bust(Command):
    action: Literal["bust"]
    execution: Execution
    reason: Literal["Duplicate fill", "Venue reversal", "Booking error"]


class Mark(Command):
    action: Literal["mark"]
    symbol: Literal["INFY", "RELIANCE", "TCS"]
    price: Price


Adjustment = Annotated[Correct | Bust, Field(discriminator="action")]
Ticket = Annotated[Control | Flow | Order | Inquiry | Correct | Bust | Mark, Field(discriminator="action")]


def message(session, cmd):
    """Build an initiator frame only from validated input and server-owned IDs."""
    if cmd.action == "logon":
        return "A", {98: 0, 108: 30}
    client = f"C{session.incoming:05d}"
    if cmd.action == "mark":
        return "U4", {11:client, 55:cmd.symbol, 31:money(cmd.price)}
    if cmd.action in ("correct", "bust"):
        fields = {11:client, 19:cmd.execution, 58:cmd.reason, 150:"G" if cmd.action=="correct" else "H"}
        if cmd.action == "correct":
            fields.update({31:money(cmd.price), 32:cmd.qty})
        return "U3", fields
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


def act(book, cmd, key):
    payload = cmd.model_dump()
    if key in book.seen:
        if payload != book.seen[key]:
            raise HTTPException(409, "Use a different idempotency key for a different action.")
        return True
    session = book.session
    if cmd.session != book.id or cmd.expected != session.incoming:
        raise HTTPException(409, "Simulation changed or expired. Refresh before continuing.")
    if cmd.action == "reset":
        book.reset()
    else:
        required = "NEW" if cmd.action == "logon" else "ACTIVE"
        if session.stage != required:
            raise HTTPException(409, "Check the session state before sending this message.")
        kind, fields = message(session, cmd)
        replies = session.receive(wire.encode(kind, session.incoming, fields))
        if kind in ("U3", "U4"):
            result = wire.decode(replies[0])
            if result[35] not in ("8", "U5"):
                raise HTTPException(409, result.get(58, "Adjustment rejected."))
    book.seen[key] = payload
    return False


def feed(book, after=0, epoch=None):
    """Serve only committed execution copies. Never issue a lease or a trading token."""
    if book is None:
        return dict(mode="paper", revision=0, epoch=None, reset=True, cursor=0, sequence=0,
                    frames=[], risk=None, differences=[])
    session = book.session
    reset = epoch != book.epoch or after > len(session.copies)
    start = 0 if reset else after
    frames = session.copies[start:start+64]
    view = session.snapshot()
    return dict(mode="paper", epoch=book.epoch, revision=book.revision, reset=reset,
                cursor=start+len(frames), sequence=len(session.copies), frames=frames,
                risk=view["risk"], differences=view["drop_copy"]["differences"])


async def subscribe(ws, store, authorize):
    """One independent read cursor per connection, with bounded pages and periodic re-auth."""
    import re
    cursor, epoch = ws.query_params.get("after", "0"), ws.query_params.get("epoch")
    owner = await authorize()
    if (not owner or not re.fullmatch("[0-9]{1,9}", cursor)
            or epoch is not None and not re.fullmatch("[a-f0-9]{32}", epoch)
            or set(ws.query_params).difference({"after", "epoch"})):
        return await ws.close(code=1008)
    await ws.accept()
    last, cursor, heartbeat = -1, int(cursor), 0
    try:
        while True:
            revision = await run_in_threadpool(store.revision, owner)
            now = asyncio.get_running_loop().time()
            if revision != last or now >= heartbeat:
                if await authorize() != owner:
                    return await ws.close(code=1008)
                if revision == last:
                    await asyncio.wait_for(ws.send_json(dict(heartbeat=True, revision=last)), timeout=4)
                else:
                    book = await run_in_threadpool(store.read, owner)
                    while True:
                        page = await run_in_threadpool(feed, book, cursor, epoch)
                        await asyncio.wait_for(ws.send_json(page), timeout=4)
                        cursor, epoch, last = page["cursor"], page["epoch"], page["revision"]
                        if cursor == page["sequence"]:
                            break
                heartbeat = now+5
            try:
                incoming = await asyncio.wait_for(ws.receive(), timeout=.35)
            except asyncio.TimeoutError:
                continue
            if incoming["type"] != "websocket.disconnect":
                await ws.close(code=1008)
            return
    except (Damaged, SQLAlchemyError):
        await ws.close(code=1011)
    except (OSError, TimeoutError, WebSocketDisconnect):
        return


def router(token, enabled, engine=None, account="demo"):
    routes = APIRouter(prefix=BASE)
    store = Store(engine, account, publish=clearing_store.publish)
    instance = uuid4().hex
    testing = Lock()

    def scope(request):
        if not enabled:
            raise HTTPException(403, "Start the simulator with the demo source.")
        principal = request.state.user
        return str(principal["id"]) if principal else "personal"

    def result(request, body=None, key=None):
        owner = scope(request)

        def update(book):
            now = int(time())
            if now - book.touched >= IDLE:
                if body:
                    raise HTTPException(409, "Session lease expired. Refresh to resume.")
                book.id, book.touched = uuid4().hex, now
            if book.process != instance:
                if book.process:
                    book.restarts += 1
                book.session.recover_delivery()
            replayed = act(book, body, key) if body else False
            book.process = instance
            if body and not replayed:
                book.touched = now
            return replayed

        try:
            book, replayed = store.run(owner, update)
        except (Damaged, SQLAlchemyError) as exc:
            raise HTTPException(503, "FIX storage unavailable or inconsistent. Verify the backup before recovery.") from exc
        view = book.session.snapshot()
        view["drop_copy"]["epoch"] = book.epoch
        view["recovery"].update(persistent=True, restores=book.restarts, revision=book.revision, instance=instance)
        return dict(mode="paper", session=book.id, csrf=token, replayed=replayed, **view)

    @routes.post("/preview")
    def preview(request: Request, body: Adjustment, key: Key):
        try:
            book = store.read(scope(request))
        except (Damaged, SQLAlchemyError) as exc:
            raise HTTPException(503, "Cannot verify the paper book.") from exc
        if book is None or int(time()) - book.touched >= IDLE:
            raise HTTPException(409, "Refresh the simulation.")
        before = book.session.snapshot()
        act(book, body, "preview-"+uuid4().hex)
        after = book.session.snapshot()
        return dict(mode="paper", before=before["summary"], after=after["summary"], risk=after["risk"],
                    adjustments=after["journal"][0]["id"]-before["journal"][0]["id"])

    @routes.get("/drop-copy")
    def copies(request: Request, after: Annotated[int, Query(ge=0)] = 0,
               epoch: Annotated[str, Query(pattern="^[a-f0-9]{32}$")] | None = None):
        try:
            return feed(store.read(scope(request)), after, epoch)
        except (Damaged, SQLAlchemyError) as exc:
            raise HTTPException(503, "Cannot verify the execution feed.") from exc

    @routes.get("/revision")
    def revision(request: Request):
        try:
            return {"revision": store.revision(scope(request)), "instance": instance}
        except SQLAlchemyError as exc:
            raise HTTPException(503, "FIX storage unavailable.") from exc

    @routes.post("/recovery")
    async def recovery(request: Request, body: StrictBody, key: Key):
        scope(request)
        if not testing.acquire(blocking=False):
            raise HTTPException(409, "A loopback test is already running.")
        try:
            from edgedesk.trading.fix_drill import recovery_demo
            return await asyncio.wait_for(recovery_demo(), timeout=20)
        except (OSError, RuntimeError, ValueError, KeyError, SQLAlchemyError, asyncio.IncompleteReadError) as exc:
            raise HTTPException(503, "Paper recovery check failed. Check storage and loopback access.") from exc
        finally:
            testing.release()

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

    routes.include_router(clearing_api.router(engine, account, scope, token))
    return routes
