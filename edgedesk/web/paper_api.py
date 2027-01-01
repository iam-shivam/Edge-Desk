"""Loopback FastAPI host for Edge Desk and its isolated paper order book."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import json
import logging
import os
import re
import secrets
import threading
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request, Header, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
import uvicorn

from edgedesk.web import terminal
from edgedesk.accounts import team_access as access
from edgedesk.streaming.stream_bus import EventBus
from edgedesk.derivatives import derivatives
from edgedesk.risk import risk_api
from edgedesk.backtesting import replay_api
from edgedesk.backtesting import experiment_api
from edgedesk.settlement import posttrade_api
from edgedesk.settlement import trade_api
from edgedesk.settlement import servicing_api
from edgedesk.settlement.servicing_store import ServicingStore
from edgedesk.settlement.nav_store import NavStore
from edgedesk.settlement.trade_store import TradeStore, TradeWorker
from edgedesk.settlement import close_api
from edgedesk.settlement.daily_close import DailyClose
from edgedesk.settlement.close_supervisor import CloseSupervisor
from edgedesk.backtesting import study_audit
from edgedesk.operations import observability
from edgedesk.operations import operations_api
from edgedesk.operations.outbox import Outbox, OutboxWorker
from edgedesk.backtesting.experiment_store import ExperimentStore, ExperimentWorker
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.risk import risk_engine
from edgedesk.risk.risk_store import RiskStore, RiskWorker
from edgedesk.settlement import statement_check
from edgedesk.streaming.live_stream import LiveStream
from edgedesk.trading.exchange import Exchange, delta
from edgedesk.risk import margin_api, margin_store
from edgedesk.settlement import accounting_api, accounting_store, lifecycle_api, lifecycle_worker
from edgedesk.trading import algorithm_api, exchange_api, fix_api, routing_api, intelligence_api
from edgedesk.trading.intelligence_store import Intelligence
from edgedesk.trading.exchange_journal import HistoryError
from edgedesk.trading.paper_seed import paise
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, fresh
from edgedesk.web.assets import asset_path
from edgedesk.market.research import SYMS, IST

log = logging.getLogger("uvicorn.error")
API = "/api/v1/paper"
DERIV = "/api/v1/derivatives"
ASSETS = set(terminal.ASSETS)
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Units = Annotated[int, Field(ge=1, le=1_000_000)]
Price = Annotated[int, Field(ge=1, le=100_000_000)]
Limit = Annotated[int, Field(ge=1, le=1_000_000_000)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Order(Command):
    symbol: str
    side: Literal["BUY", "SELL"]
    kind: Literal["MARKET", "LIMIT", "STOP"]
    qty: Units
    price: Price | None = None


class Cancel(Command):
    order_id: Annotated[int, Field(gt=0, le=2_147_483_647)]


class ExchangeOrder(Order):
    kind: Literal["MARKET", "LIMIT"]
    tif: Literal["GTC", "IOC", "FOK"]
    replace_id: Annotated[int, Field(gt=0, le=2_147_483_647)] | None = None
    expected_filled: Annotated[int, Field(ge=0, le=1_000_000)] | None = None


class Tick(Command):
    symbol: str
    price: Price
    volume: Units


class Halt(Command):
    enabled: bool


class Limits(Command):
    max_order: Limit
    max_symbol: Limit
    max_gross: Limit
    daily_loss: Limit


class Preview(Command):
    text: Annotated[str, Field(min_length=1, max_length=260)]


class Statement(Command):
    csv_text: Annotated[str, Field(min_length=1, max_length=16384)]


class Assumptions(Command):
    spot: float
    rate: float
    dividend: float


class OptionPrice(Assumptions):
    kind: Literal["CE", "PE"]
    strike: float
    days: float
    iv: float | None = None
    premium: float | None = None


class OptionChain(Assumptions):
    symbol: Literal["NIFTY", "BANKNIFTY"]
    as_of: Annotated[str, Field(max_length=19)]
    csv_text: Annotated[str, Field(min_length=1, max_length=65536)]


def local_host(host):
    return bool(re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host))


def ingest(store, data, seen):
    """Feed only fresh closes to the simulated account, once per ticker and bar."""
    when = store.clock().isoformat()
    for symbol in SYMS:
        row = data.get(symbol)
        if not row or not row.get("stamp"):
            continue
        try:
            stamp = datetime.fromisoformat(row["stamp"]).astimezone(IST).isoformat()
            if seen.get(symbol) == stamp or not fresh(stamp, when):
                continue
            volume = min(1_000_000, int(row["series"][-1][5]))
            price = paise(row["price"])
            if volume < 1 or not 1 <= price <= 100_000_000:
                continue
            cmd = dict(action="tick", symbol=symbol, bar=stamp, price=price, volume=volume)
            store.submit(f"bar:{symbol}:{stamp}", cmd)
            seen[symbol] = stamp
        except (ArithmeticError, ValueError, KeyError, TypeError, IndexError):
            log.warning("Invalid or revised scanner bar for %s", symbol)


def monitor(store, stop):
    seen = {}
    while not stop.is_set():
        with terminal.LOCK:
            data = terminal.STATE.get("data", {})
        try:
            ingest(store, data, seen)
        except SQLAlchemyError:
            log.warning("Paper quote update deferred because storage is unavailable")
        stop.wait(5)


def create_app(source="demo", store=None, run_dashboard=True, bus=None, run_risk_worker=True,
               run_experiment_worker=True, *, team=False, workspace="default", run_outbox_worker=True,
               run_close_worker=True, _hub=None, _target=("home", "main"), _slot=None, otlp_endpoint="",
               recovery_hold=False):
    """Use one worker and one account namespace per source. Never send orders."""
    if source not in ("demo", "public", "monetry", "kite"):
        raise ValueError("Invalid research source")
    if not team and workspace != "default":
        raise ValueError("Named workspaces require team mode.")
    access.workspace_name(workspace)
    if store is None:
        engine = access.workspace_engine(workspace) if team else database_engine()
        store = PaperStore(engine, source)
    if store.source != source:
        raise ValueError("Account source mismatch")
    token = secrets.token_urlsafe(32)
    if team:
        from edgedesk.accounts.identity_store import IdentityStore
        from edgedesk.settlement.approval_store import ApprovalStore
        from edgedesk.accounts import identity_api
        from edgedesk.settlement import approval_api
        from edgedesk.accounts import api_keys
        from edgedesk.accounts import key_api
        from edgedesk.accounts import quota_store
        from edgedesk.accounts import quota_api
        from edgedesk.accounts import workspace_api
        from edgedesk.accounts import tenant_directory
        from edgedesk.settlement import case_store
        from edgedesk.settlement import case_api
        identity = IdentityStore(store.engine, source, secrets.token_bytes(48))
        approvals = ApprovalStore(store.engine, source)
        keys = api_keys.APIKeys(store.engine, source, identity)
        quotas = quota_store.QuotaStore(store.engine, source)
        hub = _hub
        if hub is None:
            def child(book, target, slot):
                return create_app(source, store=book, run_dashboard=run_dashboard, team=True,
                                  workspace=workspace, run_risk_worker=run_risk_worker,
                                  run_experiment_worker=run_experiment_worker,
                                  run_outbox_worker=run_outbox_worker,
                                  _hub=hub, _target=target, _slot=slot, otlp_endpoint=otlp_endpoint,
                                  recovery_hold=recovery_hold)
            hub = workspace_api.Hub(tenant_directory.Directory(identity, workspace, store.clock), child)
        prefix = tenant_directory.route(*_target).rstrip("/")
        if bus is None:
            bus = EventBus("edgedesk:team:" + (_slot or workspace) + ":" + source)
    stop = threading.Event()
    stream = LiveStream(store, bus=bus)
    exchange = Exchange(store)
    intelligence = Intelligence(exchange.hub)
    if _hub is not None:
        stream.direct = False  # Only the home instance connects to a broker.
        stream.shared_quotes = True
    risks = RiskStore(store.engine, source)
    risk_worker = RiskWorker(risks, risk_engine.calculate)
    replays = replay_api.ReplayLibrary(store.engine, source)
    if team and _hub is None:
        hub.scanner_feed = replays.scanner_feed
    elif team:
        replays.share_feed(hub.scanner_feed)
    studies = ExperimentStore(store.engine, source)
    if team:
        risks.quota = studies.quota = replays.quota = quotas
    study_worker = ExperimentWorker(studies)
    settlement = PostTradeStore(store.engine, source)
    daily = DailyClose(store, settlement, identity if team else None)
    if team:
        cases = case_store.CaseStore(store, settlement, identity, approvals)
    trades = TradeStore(store, settlement, cases if team else None)
    trade_worker = TradeWorker(trades)
    daily.servicing = ServicingStore(store, settlement, identity if team else None, cases if team else None)
    nav = NavStore(daily.servicing)
    if _hub is None:
        supervisor = CloseSupervisor(daily, store.clock, hub.directory if team else None,
                                     hub.startup if team else None)
        if team:
            hub.supervisor = supervisor
    else:
        supervisor = _hub.supervisor
    margin = margin_store.Store(store.engine, source)
    lifecycle = lifecycle_worker.Worker(store.engine, source)
    lifecycle.monitor = accounting_store.Monitor(store.engine, source)
    margin_enabled = source == "demo" and not store.scanner
    queue = Outbox(store.engine, source)
    dispatcher = OutboxWorker(queue)
    telemetry = observability.Telemetry()
    queue.traces = telemetry.traces

    @asynccontextmanager
    async def lifespan(app):
        telemetry.traces.start(otlp_endpoint)
        try:
            async with running(app):
                yield
        finally:
            await run_in_threadpool(telemetry.traces.close)

    @asynccontextmanager
    async def running(app):
        await run_in_threadpool(store.start)
        if team:
            await run_in_threadpool(identity.start)
            await run_in_threadpool(approvals.start)
            await run_in_threadpool(keys.start)
            await run_in_threadpool(quotas.start)
            if _hub is None:
                await run_in_threadpool(hub.directory.start)
        else:
            await run_in_threadpool(access.personal_check, store.engine)
        await run_in_threadpool(risks.start)
        await run_in_threadpool(replays.start)
        await run_in_threadpool(studies.start)
        await run_in_threadpool(settlement.start)
        await run_in_threadpool(daily.start)
        if team:
            await run_in_threadpool(cases.start)
        await run_in_threadpool(trades.start)
        await run_in_threadpool(daily.servicing.start)
        await run_in_threadpool(queue.start)
        if recovery_hold:
            await run_in_threadpool(app.state.control.startup_hold)
        worker = None
        trade_worker.start()
        try:
            if run_outbox_worker:
                dispatcher.start()
                if margin_enabled:
                    lifecycle.start()
            if run_risk_worker:
                risk_worker.start()
                if margin_enabled:
                    margin.start()
            if run_experiment_worker:
                study_worker.start()
            if _hub is not None:
                supervisor.attach(_target, daily)
            elif run_close_worker:
                supervisor.start()
            stream.start(enable_feeds=run_dashboard)
            await run_in_threadpool(exchange.start)
            await run_in_threadpool(intelligence.start)
            if run_dashboard and _hub is None:
                args = terminal.parse(["--source", source])
                if team:
                    args.workspace = workspace
                args.model = ""
                if source != "demo":
                    args.observe_bars = replays.observe
                if source == "monetry":
                    args.observe_quotes = stream.market
                # Research jobs run independently. No --notify, --bots or --updates.
                threading.Thread(target=terminal.run_jobs, args=(args,), daemon=True).start()
            if run_dashboard and store.scanner:
                worker = threading.Thread(target=monitor, args=(store, stop), daemon=True)
                worker.start()
            yield
        finally:
            stop.set()
            await run_in_threadpool(intelligence.close)
            await run_in_threadpool(exchange.close)
            await run_in_threadpool(trade_worker.stop)
            if _hub is None:
                await supervisor.stop()
            else:
                supervisor.detach(_target)
            if team and _hub is None:
                await hub.close()
            if run_experiment_worker:
                await run_in_threadpool(study_worker.stop)
            if run_risk_worker:
                if margin_enabled:
                    await run_in_threadpool(margin.close)
                await run_in_threadpool(risk_worker.close)
            await run_in_threadpool(stream.close)
            if worker:
                worker.join(timeout=6)
            if run_outbox_worker:
                if margin_enabled:
                    await run_in_threadpool(lifecycle.close)
                await run_in_threadpool(dispatcher.stop)
            store.engine.dispose()

    app = FastAPI(title="Edge Desk | Paper trading", version="1.17", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.team = team
    app.state.release_admin_scope = _hub is None and source == "demo"
    app.state.lifecycle = lifecycle
    app.include_router(lifecycle_api.router(lifecycle, margin_enabled, token))
    app.include_router(accounting_api.router(lifecycle, margin_enabled, token))
    app.state.margin = margin
    app.include_router(margin_api.router(margin, margin_enabled, token))
    app.state.daily_close = daily
    app.state.close_supervisor = supervisor
    app.include_router(close_api.router(daily, supervisor, _target, token))
    app.state.accepting = True
    if team:
        app.state.cookie_prefix = prefix
        app.state.cookie_tag = _slot or ""
        app.state.hub = hub
        app.state.keys = keys
        app.state.cases = cases
        app.include_router(case_api.router(cases, token))
        app.state.quotas = quotas
        app.include_router(key_api.router(keys, token))
        app.include_router(quota_api.router(quotas))
        app.include_router(workspace_api.router(hub, _target, token))

        @app.exception_handler(quota_store.QuotaExceeded)
        async def too_many(request, exc):
            return JSONResponse({"detail":str(exc), "scope":exc.scope}, status_code=429,
                                headers={"Retry-After":str(exc.retry_after), "Cache-Control":"no-store"})

        app.state.identity = identity
        app.state.approvals = approvals
        app.include_router(identity_api.router(identity, token))
        app.include_router(approval_api.router(approvals, store, settlement, identity))
    app.state.stream = stream
    app.state.exchange = exchange
    app.include_router(exchange_api.router(exchange, trades, token))
    app.include_router(fix_api.router(token, enabled=source == "demo" and not store.scanner,
                                      engine=store.engine, account=store.source))
    app.include_router(algorithm_api.router(exchange, trades, token))
    app.include_router(routing_api.router(exchange.hub, trades, token))
    app.state.intelligence = intelligence
    app.include_router(intelligence_api.router(intelligence, token))
    app.state.risks = risks
    app.state.risk_worker = risk_worker
    app.include_router(risk_api.router(store, risks, risk_worker, token))
    app.state.replay = replays
    app.include_router(replay_api.router(replays, token))
    app.state.experiments = studies
    app.state.experiment_worker = study_worker
    app.state.posttrade = settlement
    app.state.trades = trades
    app.state.trade_worker = trade_worker
    app.include_router(trade_api.router(trades, trade_worker, token))
    app.state.servicing = daily.servicing
    app.state.nav = nav
    app.include_router(servicing_api.router(daily.servicing, nav, token))
    app.state.telemetry = telemetry
    app.state.outbox = queue
    app.state.outbox_worker = dispatcher
    app.include_router(operations_api.router(app, store, token))
    app.include_router(experiment_api.router(studies, study_worker, replays, token))
    app.include_router(posttrade_api.router(settlement, store, token))

    @app.get(experiment_api.BASE + "/{run_id}/audit")
    def audit_experiment(run_id: int):
        if not 0 < run_id <= 2_147_483_647:
            raise HTTPException(404, "Experiment unavailable.")
        try:
            run = studies.detail(run_id)
        except LookupError as exc:
            raise HTTPException(404, "Experiment unavailable.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if run["status"] != "completed":
            raise HTTPException(409, "Wait for the experiment to finish.")
        return study_audit.reconcile(run["report"], run["config"])

    @app.middleware("http")
    async def local_only(request, call_next):
        host = request.headers.get("host", "").lower()
        if not local_host(host):
            return JSONResponse({"detail":"Use the local dashboard address."}, status_code=403)
        if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            return JSONResponse({"detail":"Cross-site request denied."}, status_code=403)
        path = request.url.path
        request.state.user = None
        rate = None
        bearer = "authorization" in request.headers
        if bearer and not team and path.startswith("/api/"):
            return JSONResponse({"detail":"API keys require Team Desk."}, status_code=401)
        if team:
            public = (request.method == "GET" and (
                path in ("/", "/api/v1/health", "/favicon.ico") or path[1:] in ASSETS))
            auth_entry = ((request.method == "GET" and path == access.AUTH+"/session") or
                          (request.method == "POST" and path in {
                              access.AUTH+"/login", access.AUTH+"/refresh", access.AUTH+"/logout"}))
            if not public:
                try:
                    if bearer:
                        headers = request.headers.getlist("authorization")
                        match = re.fullmatch(r"Bearer (edk_[A-Za-z0-9_-]{43})", headers[0]) if len(headers) == 1 else None
                        principal = await run_in_threadpool(keys.authenticate, match[1]) if match else None
                        if not principal:
                            return JSONResponse({"detail":"Invalid or expired API key."}, status_code=401)
                        if not api_keys.permitted(principal, request.method, path):
                            return JSONResponse({"detail":"API key scope denied."}, status_code=403)
                    else:
                        principal = await run_in_threadpool(identity.authenticate, identity_api.access_cookie(request))
                except SQLAlchemyError:
                    return JSONResponse({"detail":"Account service is unavailable."}, status_code=503)
                request.state.user = principal
                if principal:
                    observability.set_actor(principal['username'])
                if not auth_entry:
                    sid = request.headers.get("x-edge-session")
                    if not principal or (sid is not None and sid != principal.get("session_id")):
                        return JSONResponse({"detail":"Sign in to this workspace."}, status_code=401)
                    if path in access.PROTECTED:
                        return JSONResponse({"detail":"Submit a request in Approvals. Direct changes are disabled."},
                                            status_code=403)
                    if not access.permitted(request.method, path, principal["role"]):
                        return JSONResponse({"detail":"Your role cannot perform this operation."}, status_code=403)
                    if not path.startswith((access.AUTH, key_api.BASE, quota_api.BASE, workspace_api.BASE)):
                        try:
                            rate = await run_in_threadpool(quotas.consume, principal["id"], principal.get("key_id"))
                        except quota_store.QuotaExceeded as exc:
                            return await too_many(request, exc)
                        except SQLAlchemyError:
                            return JSONResponse({"detail":"Usage service is unavailable."}, status_code=503)
        else:
            observability.set_actor("personal")
        if request.method == "POST":
            if request.headers.get("origin") not in (None, "http://" + host):
                return JSONResponse({"detail":"Origin denied."}, status_code=403)
            length = request.headers.get("content-length", "")
            limit = 32768 if request.url.path == API+"/statement" else 4096
            if request.url.path == risk_api.BASE+"/portfolios":
                limit = 16384
            if request.url.path == DERIV+"/chain":
                limit = 98304
            if request.url.path.startswith(replay_api.BASE + "/"):
                limit = 49152 if request.url.path.endswith("/open") else 24576
            if request.url.path.startswith(posttrade_api.BASE + "/"):
                limit = 32768 if request.url.path.endswith("/statement") else 16384
            if team and path.startswith(case_api.BASE + "/") and path.endswith(("/import", "/submit")):
                limit = 327680 if path.endswith("/submit") else 32768
            if path in (trade_api.BASE + "/preview", trade_api.BASE + "/import"):
                limit = 327680
            if path.startswith(servicing_api.ACTIONS + "/") and path.endswith(("/import", "/amend")):
                limit = 98304
            if path == access.QUEUE:
                limit = 16384
            if not length.isdecimal() or len(length)>6 or int(length) > limit:
                return JSONResponse({"detail":"Use a small JSON request."}, status_code=413)
            if request.headers.get("content-type","").split(";")[0].lower() != "application/json":
                return JSONResponse({"detail":"Expected application/json."}, status_code=415)
            if (team or path.startswith((API, DERIV, risk_api.BASE, replay_api.BASE,
                                         experiment_api.BASE, posttrade_api.BASE, operations_api.BASE,
                                         close_api.BASE, trade_api.BASE, servicing_api.ACTIONS,
                                         servicing_api.NAV))) and not secrets.compare_digest(
                    request.headers.get("x-edge-csrf","").encode(), token.encode()):
                return JSONResponse({"detail":"Refresh the paper desk before submitting."}, status_code=403)
        response = await call_next(request)
        if bearer and request.state.user and response.headers.get("content-type", "").startswith("application/json"):
            payload = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
            if isinstance(payload, dict):
                payload.pop("csrf", None)
            response = JSONResponse(payload, status_code=response.status_code)
        if rate:
            for field in ("limit", "remaining", "reset"):
                response.headers["X-RateLimit-" + field.title()] = str(rate[field])
        if run_outbox_worker and request.method == "POST" and path.startswith((API+"/", access.QUEUE, posttrade_api.BASE)):
            dispatcher.wake()
        response.headers.update({
            "Cache-Control":"no-store", "X-Content-Type-Options":"nosniff",
            "Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                      f"connect-src 'self' ws://{host}; frame-ancestors 'none'; "
                                      "base-uri 'none'; object-src 'none'"})
        return response

    # Register last so failed authentication and malformed requests also get a trace.
    app.middleware("http")(telemetry.middleware)
    if team and _hub is None:
        app.add_middleware(workspace_api.Routes, hub=hub, local_host=local_host)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        field = ".".join(map(str, exc.errors()[0]["loc"]))
        return JSONResponse({"detail": f"Invalid or missing field · {field}"}, status_code=422)

    @app.exception_handler(SQLAlchemyError)
    async def db_error(request, exc):
        return JSONResponse({"detail":"Paper storage unavailable. Retry with the same key."}, status_code=503)

    @app.exception_handler(HistoryError)
    async def history_error(request, exc):
        return JSONResponse({"detail":str(exc)}, status_code=409)

    @app.get("/api/v1/health")
    def health():
        with store.engine.connect() as db:
            db.execute(text("SELECT 1"))
        return dict(status="ok", mode="paper", storage=store.dialect, source=source)

    @app.get(API)
    def portfolio():
        return dict(store.read(), csrf=token)

    @app.get(API+"/reconcile")
    def reconcile():
        return store.reconcile()

    @app.post(DERIV+"/price")
    def option_price(body: OptionPrice):
        """Price from annual IV in percent, or infer IV from a rupee premium."""
        try:
            return derivatives.price(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post(DERIV+"/chain")
    def option_chain(body: OptionChain):
        """Calculate a single IST chain snapshot without storing uploaded rows."""
        try:
            return derivatives.from_csv(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post(API+"/statement")
    def compare_statement(body: Statement):
        """Read only. Never retain imported rows or adjust the paper account."""
        data = store.read()
        try:
            comparison = statement_check.compare(data["account"], body.csv_text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return dict(comparison, revision=data["revision"], as_of=data["as_of"])

    @app.get("/api/v1/stream")
    def stream_snapshot():
        return stream.frame()

    async def socket_authorized(ws, roles=access.BOOK, *, owner=False):
        host = ws.headers.get("host","").lower()
        if (not local_host(host) or ws.headers.get("origin") != "http://" + host
                or ws.headers.get("sec-fetch-site") not in (None, "same-origin", "none")
                or not app.state.accepting or "authorization" in ws.headers):
            return False
        if not team:
            return "personal" if owner else True
        try:
            principal = await run_in_threadpool(identity.authenticate, identity_api.access_cookie(ws))
            if principal is None or principal["role"] not in roles:
                return False
            return str(principal["id"]) if owner else True
        except SQLAlchemyError:
            return False

    @app.websocket("/ws/v1/lifecycle")
    async def lifecycle_socket(ws: WebSocket):
        if not margin_enabled:
            return await ws.close(code=1008)
        await margin_api.subscribe(ws, lifecycle, lambda: socket_authorized(ws, access.TRADE, owner=True))

    @app.websocket("/ws/v1/margin")
    async def margin_socket(ws: WebSocket):
        if not margin_enabled:
            return await ws.close(code=1008)
        await margin_api.subscribe(ws, margin, lambda: socket_authorized(ws, access.TRADE, owner=True))

    @app.websocket("/ws/v1/fix")
    async def fix_socket(ws: WebSocket):
        if source != "demo" or store.scanner:
            return await ws.close(code=1008)
        await fix_api.subscribe(ws, fix_api.Store(store.engine, store.source),
                                lambda: socket_authorized(ws, access.TRADE, owner=True))

    @app.get(API + "/depth")
    def market_depth(symbol: str):
        if store.scanner:
            raise HTTPException(403, "Start Paper Desk with the demo source to use simulated depth.")
        if symbol not in SYMS:
            raise HTTPException(422, "Choose a watchlist symbol.")
        return dict(frame=exchange.snapshot(symbol), symbols=list(SYMS), csrf=token)

    @app.post(API + "/exchange")
    def place_exchange_order(body: ExchangeOrder, key: Key):
        if store.scanner:
            raise HTTPException(403, "Simulated exchange orders require the demo source.")
        if body.symbol not in SYMS or (body.replace_id is None) != (body.expected_filled is None):
            raise HTTPException(422, "Choose a watchlist symbol and check replacement details.")
        try:
            result = exchange.submit(key, body.model_dump(exclude_none=True))
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if not result["accepted"]:
            raise HTTPException(409, result["receipt"]["message"])
        return result

    async def book_socket(ws, feed, incremental):
        symbol = ws.query_params.get("symbol")
        if exchange.stop.is_set() or store.scanner or symbol not in SYMS or not await socket_authorized(ws):
            return await ws.close(code=1008)
        await ws.accept()
        await run_in_threadpool(feed.watch, symbol, 1)
        try:
            await run_in_threadpool(feed.snapshot, symbol)
            previous = None
            heartbeat = 0
            while not exchange.stop.is_set():
                if symbol in feed.blocked:
                    return await ws.close(code=1011)
                frame = feed.frames[symbol]
                now = asyncio.get_running_loop().time()
                if frame is not previous or now >= heartbeat:
                    if not await socket_authorized(ws):
                        return await ws.close(code=1008)
                    # A stalled worker must not masquerade as fresh depth.
                    if frame is previous:
                        return await ws.close(code=1013)
                    payload = delta(previous, frame) if incremental else frame
                    await asyncio.wait_for(ws.send_json(payload), timeout=5)
                    previous, heartbeat = frame, now + 6
                try:
                    incoming = await asyncio.wait_for(ws.receive(), timeout=.15)
                except asyncio.TimeoutError:
                    continue
                if incoming["type"] == "websocket.disconnect":
                    return
                return await ws.close(code=1008)
        except HistoryError:
            return await ws.close(code=1011)
        except (WebSocketDisconnect, OSError, asyncio.TimeoutError):
            return
        finally:
            await run_in_threadpool(feed.watch, symbol, -1)

    @app.websocket("/ws/v1/depth")
    async def market_depth_socket(ws: WebSocket):
        await book_socket(ws, exchange, incremental=True)

    @app.websocket("/ws/v1/routing")
    async def venue_stream(ws: WebSocket):
        await book_socket(ws, exchange.hub, incremental=False)

    @app.websocket("/ws/v1/surveillance")
    async def surveillance_socket(ws: WebSocket):
        """Coalesced change notifications. Evidence stays behind the scoped HTTP API."""
        if not await socket_authorized(ws, access.MONITOR):
            return await ws.close(code=1008)
        await ws.accept()
        last, heartbeat = None, 0
        try:
            while not intelligence.stop.is_set():
                version = intelligence.monitor.sequence
                now = asyncio.get_running_loop().time()
                if last != version or now >= heartbeat:
                    if not await socket_authorized(ws, access.MONITOR):
                        return await ws.close(code=1008)
                    await asyncio.wait_for(ws.send_json(dict(sequence=version, changed=last!=version)), 5)
                    last, heartbeat = version, now+5
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=.2)
                except asyncio.TimeoutError:
                    continue
                if msg["type"] != "websocket.disconnect":
                    await ws.close(code=1008)
                return
        except (WebSocketDisconnect, OSError, asyncio.TimeoutError):
            return

    @app.websocket("/ws/v1/stream")
    async def stream_socket(ws: WebSocket):
        cursor = ws.query_params.get("cursor","0")
        session = ws.query_params.get("session")
        if (not re.fullmatch("[0-9]{1,16}", cursor)
                or session is not None and not re.fullmatch("[0-9a-f]{32}", session)):
            return await ws.close(code=1008)
        if not await socket_authorized(ws):
            return await ws.close(code=1008)
        await ws.accept()
        last = int(cursor)
        if last and session is None:
            session = "reset"
        heartbeat = 0
        try:
            while not stream.quit.is_set():
                if not app.state.accepting:
                    return await ws.close(code=1008)
                t = asyncio.get_running_loop().time()
                if t >= heartbeat or stream.bus.status()["cursor"] != last:
                    if not await socket_authorized(ws):
                        return await ws.close(code=1008)
                    frame = stream.frame(last, session)
                    await asyncio.wait_for(ws.send_json(frame), timeout=5)
                    last, session = frame["cursor"], frame["session"]
                    heartbeat = t + 4
                try:
                    incoming = await asyncio.wait_for(ws.receive(), timeout=.2)
                except asyncio.TimeoutError:
                    continue
                if incoming["type"] == "websocket.disconnect":
                    return
                # This is a receive-only channel. Orders belong to the protected HTTP API.
                return await ws.close(code=1008)
        except (WebSocketDisconnect, OSError):
            return

    def transact(key, action, body):
        command = dict(action=action, **body.model_dump(exclude_none=True))
        if "symbol" in command and command["symbol"] not in SYMS:
            raise HTTPException(422, "Choose a watchlist symbol.")
        try:
            result = store.submit("intent:" + key, command)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if not result["accepted"]:
            raise HTTPException(409, result["receipt"]["message"])
        return dict(result, csrf=token)

    @app.post(API+"/order")
    def order(body: Order, key: Key):
        """Create a simulated order, with optional limit or stop price in paise."""
        return transact(key, "order", body)

    @app.post(API+"/cancel")
    def cancel(body: Cancel, key: Key):
        return transact(key, "cancel", body)

    @app.post(API+"/tick")
    def tick(body: Tick, key: Key):
        if store.scanner:
            raise HTTPException(403, "Manual quotes are restricted to the simulated feed.")
        return transact(key, "tick", body)

    @app.post(API+"/halt")
    def halt(body: Halt, key: Key, request: Request):
        if team and not body.enabled and request.state.user["role"] not in access.CONTROL:
            raise HTTPException(403, "A risk manager or administrator must resume trading.")
        return transact(key, "halt", body)

    @app.post(API+"/limits")
    def limits(body: Limits, key: Key):
        return transact(key, "limits", body)

    @app.get("/", include_in_schema=False)
    def dashboard():
        flags = (f' data-team="true" data-workspace="{workspace}" data-source="{source}"'
                 f' data-org="{_target[0]}" data-account="{_target[1]}" data-prefix="{prefix}"') if team else ""
        page = terminal.page()
        if team:
            page = page.replace("PERSONAL WORKSPACE", "TEAM WORKSPACE")
        return HTMLResponse(page.replace("<body>", '<body data-paper-desk="true"' + flags + '>'))

    @app.get("/api/state")
    def state():
        return Response(terminal.payload(team=True) if team else terminal.payload(), media_type="application/json")

    @app.get("/api/health")
    def feeds():
        with terminal.LOCK:
            return dict(terminal.STATE["health"])

    @app.get("/api/nse")
    def nse(symbol: str, months: int):
        if source == "demo":
            raise HTTPException(403, "Demo mode is offline.")
        symbol = symbol.strip().upper()
        try:
            terminal.nse_mcp.validate(symbol, months)
        except ValueError as exc:
            raise HTTPException(400, "Check the symbol and period.") from exc
        try:
            return terminal.nse_mcp.research(symbol, months)
        except Exception as exc:
            raise HTTPException(503, "NSE research unavailable.") from exc

    @app.post("/api/bot-preview")
    def preview(body: Preview):
        if source == "demo":
            raise HTTPException(403, "Demo mode is offline.")
        try:
            return {"answer": terminal.private_bots.reply(body.text.strip())}
        except Exception as exc:
            raise HTTPException(503, "Preview unavailable.") from exc

    @app.get("/{asset}", include_in_schema=False)
    def assets(asset: str):
        if asset == "favicon.ico":
            return Response(status_code=204)
        if asset not in ASSETS:
            raise HTTPException(404)
        kind = "text/css" if asset.endswith(".css") else "text/javascript"
        return Response(asset_path(asset).read_bytes(), media_type=kind)

    return app


def main():
    parser = argparse.ArgumentParser(description="Run the paper-only Edge Desk API")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--host", choices=("127.0.0.1", "0.0.0.0"), default="127.0.0.1")
    parser.add_argument("--source", choices=("demo", "public", "kite", "monetry"), default="demo")
    parser.add_argument("--team", action="store_true", help="Require sign-in and dual approval")
    parser.add_argument("--recovery-hold", action="store_true",
                        help="Pause orders, settlement and delivery before starting workers")
    parser.add_argument("--workspace", default="default", help="Independent local team database or PostgreSQL schema")
    setup = parser.add_mutually_exclusive_group()
    setup.add_argument("--init-admin", action="store_true", help="Enroll the first administrator and exit")
    setup.add_argument("--setup", action="store_true", help="Prompt only on the first interactive team startup")
    args = parser.parse_args()
    if not args.team and (args.init_admin or args.setup or args.workspace != "default"):
        parser.error("Specify --team to use team workspace options.")
    if args.team and args.host != "127.0.0.1":
        parser.error("Start Team Desk on loopback.")
    try:
        if args.init_admin or args.setup:
            access.initialize_team(args.source, args.workspace, args.init_admin)
        if args.init_admin:
            raise SystemExit(0)
        application = create_app(args.source, team=args.team, workspace=args.workspace,
                                 recovery_hold=args.recovery_hold,
                                 otlp_endpoint=os.getenv("EDGE_OTLP_ENDPOINT", ""))
    except ValueError as exc:
        parser.error(str(exc))
    except SQLAlchemyError:
        parser.error("Cannot open the database. Check workspace access and schema permissions.")
    uvicorn.run(application, host=args.host, port=args.port, proxy_headers=False,
                ws="websockets-sansio", ws_max_size=4096)


if __name__ == "__main__":
    main()
