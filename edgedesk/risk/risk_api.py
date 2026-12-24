"""Protected portfolio routes. Freeze market inputs once, before queueing work."""
from datetime import date, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from edgedesk.web import terminal
from edgedesk.trading.paper_store import Conflict
from edgedesk.market.research import IST, SYMS

BASE = "/api/v1/risk"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Amount = Annotated[float, Field(ge=0, le=1e12)]
Mark = Annotated[float, Field(ge=.000001, le=1e8)]
Rate = Annotated[float, Field(ge=-25, le=100)]
Id = Annotated[int, Field(gt=0, le=2147483647)]


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Equity(Inputs):
    kind: Literal["EQ"]
    symbol: str
    units: Annotated[int, Field(gt=0, le=1_000_000)]
    entry: Annotated[float, Field(ge=0, le=1e8)]
    spot: Mark


class Option(Inputs):
    kind: Literal["CE", "PE"]
    symbol: Literal["NIFTY", "BANKNIFTY"]
    units: Annotated[int, Field(ge=-1_000_000, le=1_000_000)]
    entry: Annotated[float, Field(ge=0, le=1e8)]
    spot: Mark
    strike: Mark
    iv: Annotated[float, Field(ge=.000001, le=10000)]
    rate: Rate
    dividend: Rate
    expiry: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


class Shock(Inputs):
    spot_pct: Annotated[float, Field(ge=-99, le=500)]
    iv_pp: Annotated[float, Field(ge=-100, le=500)]
    days: Annotated[float, Field(ge=0, le=3650)]


class Save(Inputs):
    name: Annotated[str, Field(min_length=1, max_length=64)]
    portfolio_id: Id | None = None
    expected_version: Annotated[int, Field(ge=0, le=2147483647)] = 0
    origin: Literal["manual", "paper", "strategy", "replay"]
    shock: Shock
    paper_revision: Annotated[int, Field(ge=0)] | None = None
    positions: Annotated[list[Annotated[Equity | Option, Field(discriminator="kind")]],
                         Field(min_length=1, max_length=12)] | None = None
    cash: Amount | None = None
    costs: Amount | None = None
    as_of: Annotated[str, Field(max_length=40)] | None = None
    quote_source: Literal["Synthetic example", "Monetry / Angel One", "Imported CSV"] | None = None


class Retry(Inputs):
    job_id: Id


def _history(positions, stamp, source):
    """Capture only held stocks and completed daily bars at or before this clock."""
    if any(p["kind"] != "EQ" for p in positions):
        return None
    with terminal.LOCK:
        series = terminal.STATE.get("quant", {}).get("risk_history")
        if not series or terminal.STATE.get("source") != source:
            return None
    days = series["dates"]
    last = stamp.date().isoformat()
    stop = sum(day < last or (day == last and stamp.time() >= time(15, 30)) for day in days)
    if stop < 253:
        return None
    names = sorted({p["symbol"] for p in positions})
    if not all(s in series["prices"] for s in names):
        return None
    return dict(dates=days[stop-253:stop], prices={s:series["prices"][s][stop-253:stop] for s in names},
                source="Fictional daily series" if source == "demo" else "Yahoo Finance · adjusted closes")


def _paper_snapshot(book, revision):
    snapshot = book.read()
    if snapshot["revision"] != revision:
        raise Conflict("Paper holdings changed. Reopen the paper snapshot before saving.")
    account = snapshot["account"]
    if not account["positions"]:
        raise ValueError("The paper account has no filled positions.")
    if not account["integrity"]["ok"]:
        raise Conflict("Paper ledger check failed. Reconcile the account first.")
    positions = []
    for p in account["positions"]:
        quote = account["quotes"][p["symbol"]]
        if book.scanner and not quote.get("fresh"):
            raise ValueError(f"Wait for a fresh completed bar for {p['symbol']}.")
        positions.append(dict(symbol=p["symbol"], kind="EQ", units=p["qty"],
                              entry=p["cost"] / (100 * p["qty"]), spot=p["price"] / 100))
    return dict(as_of=snapshot["as_of"], origin="paper", source="Paper Desk · "+book.source,
                cash=account["summary"]["cash"] / 100, costs=0, positions=positions,
                paper_revision=revision, open_orders=account["summary"]["open_orders"])


def _custom(body, book):
    if body.positions is None or body.cash is None or body.costs is None:
        raise ValueError("Supply positions, uninvested cash and total costs.")
    if body.paper_revision is not None:
        raise ValueError("Only paper snapshots can reference paper revisions.")
    strategy = body.origin == "strategy"
    if strategy:
        if not body.as_of or not body.quote_source:
            raise ValueError("Include the strategy quote source and timestamp.")
        try:
            as_of = datetime.fromisoformat(body.as_of)
            if as_of.tzinfo is None:
                raise ValueError
            as_of = as_of.astimezone(IST)
        except (ValueError, OverflowError) as exc:
            raise ValueError("Use an offset-aware strategy timestamp.") from exc
    else:
        if body.as_of or body.quote_source:
            raise ValueError("Manual equity marks use the server clock.")
        as_of = book.clock().astimezone(IST)
    rows, spots = [], {}
    for leg in body.positions:
        item = leg.model_dump()
        if spots.setdefault(leg.symbol, leg.spot) != leg.spot:
            raise ValueError("Use one spot per underlying.")
        if isinstance(leg, Equity):
            if leg.symbol not in SYMS:
                raise ValueError("Choose a watchlist stock.")
        else:
            if not strategy or not leg.units:
                raise ValueError("Only strategies accept non-zero signed option units.")
            expiry = datetime.combine(date.fromisoformat(leg.expiry), time(15, 30), tzinfo=IST)
            days = (expiry - as_of).total_seconds() / 86400
            if not 1/86400 <= days <= 3650:
                raise ValueError("Choose contracts unexpired at the snapshot time.")
            item["days"] = days
        rows.append(item)
    if strategy and not any(r["kind"] != "EQ" for r in rows):
        raise ValueError("Provide at least one option for a strategy.")
    return dict(origin=body.origin, as_of=as_of.isoformat(), source=body.quote_source or "Manual marks",
                cash=body.cash, costs=body.costs, positions=rows)


def _snapshot(body, book, risks):
    if bool(body.portfolio_id) != bool(body.expected_version):
        raise ValueError("Use a portfolio ID with its current positive version, or start at version zero.")
    if body.origin in ("paper", "replay") and any(x is not None for x in
            (body.positions, body.cash, body.costs, body.as_of, body.quote_source)):
        raise ValueError("Paper and replay inputs come from stored snapshots.")
    if body.origin == "replay":
        if not body.portfolio_id or body.paper_revision is not None:
            raise ValueError("Choose a stored portfolio version to replay.")
        saved = risks.detail(body.portfolio_id, body.expected_version)
        data = dict(saved["payload"], replay_of=body.expected_version)
    else:
        if body.origin == "paper":
            if body.paper_revision is None:
                raise ValueError("Provide the reviewed paper revision.")
            data = _paper_snapshot(book, body.paper_revision)
        else:
            data = _custom(body, book)
        data["history"] = _history(data["positions"], datetime.fromisoformat(data["as_of"]), book.source)
        data["model_version"] = "3E.1"
    data["shock"] = body.shock.model_dump()
    return data


def router(book, risks, worker, token):
    routes = APIRouter(prefix=BASE)

    @routes.get("")
    def overview(dead_only: bool = False):
        return dict(risks.overview(dead_only=dead_only), csrf=token, source=book.source, storage=book.dialect,
                    worker=worker.is_alive(), symbols=list(SYMS))

    @routes.get("/portfolios/{portfolio_id}")
    def detail(portfolio_id: Id, version: Annotated[int, Query(gt=0, le=2147483647)] | None = None):
        try:
            result = risks.detail(portfolio_id, version)
        except ValueError as exc:
            raise HTTPException(404, "Portfolio version not found.") from exc
        payload = dict(result["payload"])
        payload.pop("history", None)
        return dict(result, payload=payload)

    @routes.post("/portfolios", status_code=202)
    def save(body: Save, key: Key):
        name = body.name.strip()
        if not name or not name.isprintable():
            raise HTTPException(422, "Use a visible portfolio name.")
        intent = body.model_dump(exclude_none=True)
        try:
            # Retry a lost response even if markets or the paper account have changed.
            receipt = risks.lookup(key, intent)
            if receipt is None:
                cmd = dict(name=name, portfolio_id=body.portfolio_id, expected_version=body.expected_version,
                           payload=_snapshot(body, book, risks))
                receipt = risks.save(key, cmd, intent=intent)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        worker.wake()
        return receipt

    @routes.post("/retry", status_code=202)
    def retry(body: Retry):
        try:
            receipt = risks.retry(body.job_id)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(404, "Job not found.") from exc
        worker.wake()
        return receipt

    return routes
