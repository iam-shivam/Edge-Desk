"""Role-protected inspection of the durable event queue and local runtime."""
from datetime import datetime, timezone
import json
import sqlite3
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from edgedesk.operations.interlock import CONTROL
from edgedesk.operations.canary import read_report
from edgedesk.operations import governance
from edgedesk.paths import ROOT
from edgedesk.operations.observability import CONTENT_TYPE
from edgedesk.operations.recovery import read_status
from edgedesk.operations.recovery_control import RecoveryControl
from edgedesk.trading.paper_store import Conflict

BASE = "/api/v1/ops"
Status = Literal["pending", "processing", "retry", "dead", "delivered"]
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
EventID = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]
Sequence = Annotated[int, Query(ge=0, le=2**63-1)]


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    note: str = Field(min_length=5, max_length=200)


class RecoveryDecision(Reason):
    action: Literal["hold", "check", "return", "resume"]
    version: int = Field(ge=0, le=2**63-1)
    receipt: dict | None = None


def alerts(summary, telemetry, workers):
    """Current local signals. No network calls, credentials, raw exceptions or order bodies."""
    warnings = []

    def add(message, severity="warning"):
        warnings.append(dict(severity=severity, message=message))

    counts = summary["counts"]
    worker = summary["worker"]
    if counts["dead"]:
        add(f"{counts['dead']} events exhausted automatic retries. Review the recovery queue.", "critical")
    if not worker["enabled"]:
        add("The dispatcher is disabled. Events stay in SQL until a worker starts.")
    elif not worker["alive"] or (worker["heartbeat"] and time.time() - worker["heartbeat"] > 45):
        add("Dispatcher heartbeat missing. Check the worker and database connection.", "critical")
    elif worker["last_error"]:
        add("The dispatcher reported a processing failure. Inspect recent attempts.")
    if counts["retry"]:
        add(f"{counts['retry']} events are waiting for automatic retry.")
    if summary["oldest_age"] > 60 and any(counts[k] for k in ("pending", "retry", "processing")):
        add("An outstanding event is over a minute old. Check processing capacity.")
    if not workers["stream"]:
        add("A market stream thread is offline. Check the data feed.")
    if telemetry["error_pct"] >= 5 and telemetry["window_requests"] >= 10:
        add("At least 5% of recent HTTP requests returned server errors.", "critical")
    if telemetry["sample_count"] >= 10 and (telemetry["p95_ms"] or 0) >= 1000:
        add("Recent HTTP p95 latency reached one second.")
    return warnings


def router(app, store, token):
    routes = APIRouter(prefix=BASE)
    state = app.state
    queue, telemetry = state.outbox, state.telemetry
    state.control = control = RecoveryControl(store, state.posttrade, queue, team=state.team)

    def operator(request):
        return request.state.user["username"] if state.team else "personal"

    def release_home():
        if not state.release_admin_scope:
            raise HTTPException(403, "Use the primary demo workspace for release controls.")
        pointer = getattr(state, "deployment_file", None)
        return pointer.parent if pointer else ROOT/"local"/"governed-stage"

    @routes.get("/governance")
    def release_reviews(request: Request):
        try:
            data = governance.summary(release_home())
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, RecursionError) as exc:
            raise HTTPException(503, "Unable to verify the signed release queue.") from exc
        control = not state.team or request.state.user["role"] in ("admin", "risk")
        return dict(report=data, can_review=control, csrf=token if control else None)

    @routes.post("/governance/decision")
    def signed_review(request: Request, body: dict, key: Key):
        try:
            return governance.record(release_home(), body, operator(request))
        except governance.Refused as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, RecursionError) as exc:
            raise HTTPException(422, "Cannot verify the signed reviewer decision.") from exc

    @routes.get("/canary")
    def canary():
        # The browser cannot supply a path, start a worker or approve an installation.
        pointer = getattr(state, "deployment_file", None)
        location = (pointer.parent if pointer else ROOT/"local")/"canary.json"
        try:
            data = read_report(location)
            if data and data["slot"] != getattr(state, "deployment_slot", None):
                return dict(report=None, stale=True)
            return dict(report=data, stale=False)
        except (OSError, TypeError, KeyError, ValueError, OverflowError, RecursionError) as exc:
            raise HTTPException(503, "Cannot verify the canary report.") from exc

    @routes.get("/deployments")
    def deployments():
        # Only the staging runner supplies this path. No client path or shell commands.
        path = getattr(state, "deployment_file", None)
        if path is None:
            return dict(managed=False)
        try:
            if path.stat().st_size > 131072:
                raise ValueError()
            data = json.loads(path.read_bytes())
            if data["format"] != "edge-deployments-1" or data["active"]["slot"] != state.deployment_slot:
                raise ValueError()
            keys = ("version","commit","slot","sha256","schema","activated","revision","postings","isolated")
            def release(row):
                return {k:row[k] for k in keys} if row else None
            fields = ("time","action","status","version","commit","reason","seconds")
            return dict(managed=True, format=data["format"], active=release(data["active"]),
                        previous=release(data["previous"]),
                        history=[{k:r[k] for k in fields} for r in data["history"][:30]])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(503, "Cannot verify the deployment record.") from exc

    @routes.get("/resilience")
    def readiness(request: Request):
        return dict(control.status(), csrf=token, viewer=operator(request))

    @routes.get("/resilience/receipt")
    def receipt():
        try:
            return control.checkpoint()
        except ValueError as exc:
            raise HTTPException(409, "Cannot issue a receipt. Check the hold and financial audit.") from exc

    @routes.post("/resilience/decision")
    def decide(request: Request, body: RecoveryDecision, key: Key):
        try:
            result = control.decide(operator(request), key, **body.model_dump())
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result["phase"] == "OPEN":
            state.outbox_worker.wake()
        return dict(result, csrf=token, viewer=operator(request))

    def signals():
        with store.engine.connect() as db:
            phase = db.scalar(select(CONTROL.c.phase).where(CONTROL.c.account == store.source))
        return dict(tracing=telemetry.traces.status(), backup=read_status(store.engine.url),
                    recovery_phase=phase or "BLOCKED",
                    surveillance=state.intelligence.monitor.health())

    @routes.get("/overview")
    def overview():
        summary = queue.overview()
        snapshot = telemetry.snapshot()
        threads = state.stream.threads
        workers = dict(risk=state.risk_worker.is_alive(), experiments=state.experiment_worker.is_alive(),
                       stream=bool(threads) and all(t.is_alive() for t in threads))
        return dict(as_of=datetime.now(timezone.utc).isoformat(), source=store.source, storage=store.dialect,
                    csrf=token, outbox=summary, telemetry=snapshot, workers=workers,
                    alerts=alerts(summary, snapshot, workers), diagnostics=signals())

    @routes.get("/metrics")
    def metrics():
        summary = queue.overview()
        gauges = dict(summary["counts"], worker_alive=int(summary["worker"]["alive"]),
                      oldest_seconds=summary["oldest_age"])
        for key in ("total", "indexed", "duplicates", "delivery_p95_ms"):
            if summary.get(key) is not None:
                gauges[key] = summary[key]
        text = telemetry.prometheus(gauges, signals()) + state.margin.metrics() + state.lifecycle.metrics()
        return Response(text, headers={"Content-Type":CONTENT_TYPE})

    @routes.get("/events")
    def events(after: Sequence = 0, before: Sequence | None = None,
               limit: Annotated[int, Query(ge=1, le=100)] = 50, status: Status | None = None,
               kind: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_.]{0,63}$")] = None,
               trace_id: Annotated[str | None, Query(pattern=r"^[a-f0-9]{32}$")] = None):
        try:
            return queue.list_events(after=after, before=before, limit=limit, status=status,
                                     kind=kind, trace_id=trace_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @routes.get("/events/{event_id}")
    def detail(event_id: EventID):
        try:
            return queue.detail(event_id)
        except LookupError as exc:
            raise HTTPException(404, "Event not found in this workspace.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc

    def recover(action, request, event_id, body, key):
        actor = request.state.user["username"] if state.team else "personal"
        if not body.note.isprintable():
            raise HTTPException(422, "Provide a single-line recovery reason.")
        try:
            result = action(event_id, actor, body.note, key=key)
        except LookupError as exc:
            raise HTTPException(404, "Event not found in this workspace.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        state.outbox_worker.wake()
        return result

    @routes.post("/events/{event_id}/retry")
    def retry(request: Request, event_id: EventID, body: Reason, key: Key):
        return recover(queue.retry, request, event_id, body, key)

    @routes.post("/events/{event_id}/replay")
    def replay(request: Request, event_id: EventID, body: Reason, key: Key):
        return recover(queue.replay, request, event_id, body, key)

    return routes
