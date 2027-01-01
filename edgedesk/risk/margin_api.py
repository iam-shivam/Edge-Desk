"""Paper-only margin commands and a read-only, authenticated revision stream."""
import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from edgedesk.risk.margin_store import Damaged
from edgedesk.trading import fix_store
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/paper/margin"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Qty = Annotated[int, Field(gt=0, le=999999)]
Positive = Annotated[int, Field(gt=0, le=1_000_000_000)]
Rate = Annotated[int, Field(ge=0, le=10000)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Instruction(Strict):
    expected: Annotated[int, Field(ge=0, le=10**12)]


class Position(Instruction):
    action: Literal["reserve", "close"]
    symbol: Literal["INFY", "TCS", "RELIANCE"]
    qty: Qty


class Cancel(Instruction):
    action: Literal["cancel"]
    order: Positive


class Fill(Instruction):
    action: Literal["fill"]
    order: Positive
    qty: Qty


class Transfer(Instruction):
    action: Literal["pledge", "release"]
    symbol: Literal["GILT", "ETF"]
    qty: Qty


class Haircut(Instruction):
    action: Literal["haircut"]
    symbol: Literal["GILT", "ETF"]
    bp: Rate


class Mark(Instruction):
    action: Literal["mark"]
    symbol: Literal["INFY", "TCS", "RELIANCE", "GILT", "ETF"]
    price: Annotated[int, Field(gt=0, le=100_000_000)]


class Fund(Instruction):
    action: Literal["fund"]
    amount: Positive


class Policy(Strict):
    initial: Annotated[int, Field(ge=100, le=10000)]
    maintenance: Annotated[int, Field(gt=0, le=10000)]
    warning: Annotated[int, Field(ge=100, le=10000)]
    grace: Annotated[int, Field(ge=1, le=1440)]
    concentration: Rate
    liquidity: Rate
    threshold: Positive


class Configure(Instruction):
    action: Literal["policy"]
    policy: Policy


class RiskControls(Strict):
    portfolio: bool
    automatic: bool
    correlation: Rate
    cap_bp: Annotated[int, Field(ge=100, le=10000)]
    clip: Annotated[int, Field(ge=1, le=1000)]
    cost_bp: Annotated[int, Field(ge=0, le=50)]


class ConfigureRisk(Instruction):
    action: Literal["controls"]
    controls: RiskControls


class Advance(Instruction):
    action: Literal["advance"]
    minutes: Annotated[int, Field(ge=1, le=1440)]


class Control(Instruction):
    action: Literal["reset", "refresh"]


class Import(Instruction):
    action: Literal["import"]
    epoch: Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
    fix_revision: Positive


Command = Annotated[Position | Cancel | Fill | Transfer | Haircut | Mark | Fund | Configure |
                    Advance | Control | Import | ConfigureRisk, Field(discriminator="action")]


def router(store, enabled, token):
    routes = APIRouter(prefix=BASE)

    def invoke(request, body=None, key=None, **options):
        if not enabled:
            raise HTTPException(403, "Margin Centre requires the demo source.")
        principal = request.state.user
        if (principal and body and body.action in ("pledge", "release", "haircut")
                and not options.get("preview")):
            raise HTTPException(403, "Team collateral changes require an independent approval.")
        owner = str(principal["id"]) if principal else "personal"
        try:
            result = store.run(owner, body.model_dump() if body else None, key, **options)
        except (Damaged, fix_store.Damaged, SQLAlchemyError) as exc:
            raise HTTPException(503, "Cannot verify margin storage. Review the saved history.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return dict(csrf=token, **result)

    @routes.get("")
    def read(request: Request, shock: Annotated[int, Query(ge=-9000, le=9000)] = -1000,
             volatility: Annotated[int, Query(ge=0, le=10000)] = 300,
             haircut: Annotated[int, Query(ge=0, le=10000)] = 500,
             as_of: Annotated[int, Query(gt=0, le=10**12)] | None = None,
             before: Annotated[int, Query(gt=0, le=10**12)] | None = None):
        return invoke(request, scenario=(shock, volatility, haircut), before=before, as_of=as_of)

    @routes.post("/preview")
    def preview(request: Request, body: Command, key: Key):
        return invoke(request, body, key, preview=True)

    @routes.post("")
    def commit(request: Request, body: Command, key: Key):
        return invoke(request, body, key)

    return routes


async def subscribe(ws, store, authorize):
    """Send invalidations only. The account API is authoritative for every balance."""
    owner = await authorize()
    if not owner or ws.query_params:
        return await ws.close(code=1008)
    await ws.accept()
    last, heartbeat = -1, 0
    try:
        while True:
            revision = await run_in_threadpool(store.revision, owner)
            now = asyncio.get_running_loop().time()
            if last != revision or now >= heartbeat:
                if await authorize() != owner:
                    return await ws.close(code=1008)
                await asyncio.wait_for(ws.send_json(dict(revision=revision, heartbeat=revision == last)), 4)
                last, heartbeat = revision, now+10
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=1)
            except asyncio.TimeoutError:
                continue
            if message["type"] != "websocket.disconnect":
                await ws.close(code=1008)
            return
    except SQLAlchemyError:
        await ws.close(code=1011)
    except (OSError, TimeoutError, WebSocketDisconnect):
        return
