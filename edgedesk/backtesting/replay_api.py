"""Local, account-scoped market replay API with an opt-in archive."""
from collections import OrderedDict
from functools import lru_cache
import hashlib
import json
import secrets
from threading import RLock
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import MetaData, Table, select

from edgedesk.trading.paper_store import transaction
from edgedesk.market.research import SYMS, now
from edgedesk.backtesting import market_replay as replay
from edgedesk.backtesting import replay_data

BASE = "/api/v1/replay"
Number = Annotated[int, Field(ge=1, le=75)]
Qty = Annotated[int, Field(ge=1, le=100_000)]
Bps = Annotated[int, Field(ge=0, le=500)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Open(Input):
    source: Literal["demo", "feed", "csv"]
    symbol: str
    day: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")] | None = None
    csv_text: Annotated[str, Field(max_length=32768)] | None = None


class Session(Input):
    session: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Restore(Input):
    id: Annotated[int, Field(ge=1, le=2147483647)]


class Order(Input):
    after: Number
    action: Literal["order"]
    side: Literal["BUY", "SELL"]
    kind: Literal["MARKET", "STOP", "LIMIT"]
    qty: Qty
    price: Annotated[int, Field(gt=0, le=100_000_000)] | None = None

    @model_validator(mode="after")
    def valid_price(self):
        if (self.kind == "MARKET") != (self.price is None):
            raise ValueError("Limit and stop orders require a price. Market orders do not.")
        return self


class Cancel(Input):
    after: Number
    action: Literal["cancel"]
    order_id: Annotated[int, Field(ge=1, le=100)]


class Settings(Input):
    capital: Annotated[int, Field(ge=100_000, le=1_000_000_000)]
    fee_bps: Bps
    slippage_bps: Bps
    latency: Annotated[int, Field(ge=0, le=10)]
    participation_bps: Annotated[int, Field(ge=1, le=10000)]
    loss_bps: Annotated[int, Field(ge=1, le=10000)]


class Stress(Input):
    bar: Number
    gap_pct: Annotated[int, Field(ge=-95, le=100)]
    volume_pct: Annotated[int, Field(ge=0, le=100)]
    extra_slippage: Bps
    extra_latency: Annotated[int, Field(ge=0, le=10)]


class Frame(Session):
    cursor: Number
    commands: Annotated[list[Annotated[Order | Cancel, Field(discriminator="action")]],
                        Field(max_length=100)] = Field(default_factory=list)
    settings: Settings = Field(default_factory=lambda: Settings(**replay.DEFAULTS))
    stress: Stress = Field(default_factory=lambda: Stress(**replay.STRESS))
    model: Literal["manual", "hold", "breakout", "trend"] = "manual"
    quantity: Qty = 10


@lru_cache(maxsize=1)
def _demo_dates():
    return {s:sorted(replay_data.demo(s), reverse=True) for s in SYMS}


def _digest(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


class ScannerFeed:
    """Only normalized scanner candles cross workspace boundaries."""
    def __init__(self, source):
        self.source = source
        self.lock = RLock()
        self.days = {}


class ReplayLibrary:
    """The only paths into SQL are explicit save, archive list and restore."""
    def __init__(self, engine, source, clock=now):
        self.engine, self.account, self.clock = engine, source, clock
        self.quota = None
        self.scanner_feed = ScannerFeed(source)
        self._observes = True
        self._opened_lock = RLock()
        self.opened = OrderedDict()

    def share_feed(self, feed):
        """Subscribe at startup without sharing pins, CSV uploads, quotas or SQL."""
        if not isinstance(feed, ScannerFeed) or feed.source != self.account:
            raise ValueError("A shared scanner must use the same market source.")
        self.scanner_feed = feed
        self._observes = False

    @property
    def lock(self):
        return self.scanner_feed.lock

    @property
    def feed(self):
        return self.scanner_feed.days

    @feed.setter
    def feed(self, days):
        if not self._observes:
            raise ValueError("Only the scanner can replace shared candles.")
        with self.lock:
            self.scanner_feed.days = days

    def start(self):
        with transaction(self.engine, False) as db:
            meta = MetaData()
            self.runs = Table("edge_replay_runs", meta, autoload_with=db)
            self.accounts = Table("edge_paper_accounts", meta, autoload_with=db)

    def observe(self, symbol, raw_bars, when):
        """Reuse the scanner's closed candles without another provider request."""
        if not self._observes or self.account == "demo" or symbol not in SYMS:
            return
        days = replay_data.sessions(raw_bars, when)
        with self.lock:
            self.feed[symbol] = {k:days[k] for k in sorted(days)[-31:]}

    def pin(self, source, symbol, day, bars):
        token = secrets.token_hex(16)
        with self._opened_lock:
            self.opened[token] = dict(origin=source, symbol=symbol, day=day, bars=bars)
            if len(self.opened) > 32:
                self.opened.popitem(last=False)
        return dict(session=token, source=source, symbol=symbol, day=day)

    def load(self, data):
        symbol = data.symbol
        if symbol not in SYMS:
            raise ValueError("Choose a watchlist symbol.")
        if data.source == "csv":
            if data.day or not data.csv_text:
                raise ValueError("Supply only the CSV and symbol. The day is read from the file.")
            bars = replay_data.parse_csv(data.csv_text, self.clock())
            return self.pin("csv", symbol, bars[0]["time"][:10], bars)
        if not data.day or data.csv_text is not None:
            raise ValueError("Choose an available session date.")
        if data.source == "demo":
            bars = replay_data.demo(symbol).get(data.day)
        else:
            with self.lock:
                bars = [bar.copy() for bar in self.feed.get(symbol, {}).get(data.day, ())]
        if not bars:
            raise HTTPException(404, "No complete session for this source, stock and date.")
        return self.pin("demo" if data.source == "demo" else self.account, symbol, data.day, bars)

    def resolve(self, token):
        with self._opened_lock:
            if token not in self.opened:
                raise HTTPException(404, "Replay session expired. Reopen the source or load a saved run.")
            self.opened.move_to_end(token)
            return self.opened[token]

    def archive(self):
        t = self.runs.c
        query = select(t.id,t.created,t.symbol,t.origin,t.day,t.model,t.cursor,t.summary).where(
            t.account == self.account).order_by(t.id.desc()).limit(50)
        with transaction(self.engine, False) as db:
            return [dict(r) for r in db.execute(query).mappings()]

    def save(self, tape, plan, result):
        doc = dict(tape, plan=plan, engine_version=replay.VERSION)
        digest = _digest(doc)
        with transaction(self.engine) as db:
            # A repeated save must find the same record even across concurrent requests.
            a, t = self.accounts.c, self.runs.c
            db.execute(select(a.account).where(a.account == self.account).with_for_update()).one()
            key = db.execute(select(t.id).where(t.account == self.account, t.digest == digest)).scalar_one_or_none()
            if key is None:
                if self.quota is not None:
                    self.quota.admit(db, "replay", source=self.account)
                saved = db.execute(self.runs.insert().values(**doc, account=self.account, digest=digest,
                    created=self.clock().isoformat(), model=plan["model"], cursor=plan["cursor"],
                    summary=result["summary"]))
                key = saved.inserted_primary_key[0]
            return dict(id=key)

    def restore(self, key):
        t = self.runs.c
        with transaction(self.engine, False) as db:
            row = db.execute(select(self.runs).where(t.account == self.account, t.id == key)).mappings().first()
        if row is None:
            raise HTTPException(404, "Saved run unavailable for this account.")
        doc = {k:row[k] for k in ("origin","symbol","day","bars","plan","engine_version")}
        if _digest(doc) != row.digest:
            raise HTTPException(409, "Saved market data or replay inputs have changed.")
        if row.engine_version != replay.VERSION or replay.frame(row.bars, **row.plan)["summary"] != row.summary:
            raise HTTPException(409, "Stored run no longer reproduces its original summary.")
        return dict(self.pin(row.origin, row.symbol, row.day, row.bars), plan=row.plan)


def router(library, csrf):
    routes = APIRouter(prefix=BASE)

    @routes.get("")
    def catalog():
        with library.lock:
            feed = {s:sorted(days, reverse=True) for s, days in library.feed.items() if days}
        return dict(csrf=csrf, demo=_demo_dates(), feed=feed, account=library.account,
                    archive=library.archive(), settings=replay.DEFAULTS, stress=replay.STRESS)

    @routes.post("/open")
    def open_session(body: Open):
        try:
            return library.load(body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.post("/close")
    def close_session(body: Session):
        with library._opened_lock:
            library.opened.pop(body.session, None)
        return {"closed": True}

    @routes.post("/restore")
    def restore(body: Restore):
        return library.restore(body.id)

    def evaluate(body):
        tape = library.resolve(body.session)
        plan = body.model_dump(exclude={"session"}, exclude_none=True)
        try:
            result = replay.frame(tape["bars"], **plan)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return tape, plan, result

    @routes.post("/frame")
    def get_frame(body: Frame):
        return evaluate(body)[2]

    @routes.post("/save")
    def save(body: Frame):
        if any(c.after > body.cursor for c in body.commands):
            raise HTTPException(422, "Advance to the last command or discard later commands before saving.")
        return library.save(*evaluate(body))

    return routes
