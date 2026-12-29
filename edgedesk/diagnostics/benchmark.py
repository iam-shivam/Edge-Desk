"""Bounded ASGI workload and paired query plans. Run from the source root with -m."""
import argparse
import asyncio
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path
import platform
from time import monotonic, perf_counter_ns, process_time, sleep

import httpx
from sqlalchemy import event

from edgedesk.diagnostics.benchmark_db import compare, distribution, sandbox
from edgedesk.streaming.stream_bus import EventBus
from edgedesk.trading.paper_store import PaperStore
from edgedesk.web.paper_api import API, create_app

READS = ("portfolio", "cases", "events", "overview")
PROFILES = {"reads": READS, "mixed": ("tick", *READS), "writes": ("tick",)}
PATHS = {"portfolio": API, "cases": API + "/surveillance",
         "events": "/api/v1/ops/events?limit=25", "overview": "/api/v1/ops/overview"}
STAMP = datetime.fromisoformat("2026-02-02T11:15:00+05:30")
_meter = ContextVar("benchmark_sql", default=None)


def _before(conn, cursor, statement, parameters, context, many):
    # Request context follows FastAPI into its thread pool, excluding background workers.
    meter = _meter.get()
    if meter is not None:
        meter[0] += 1
        context._bench_start = perf_counter_ns()


def _after(conn, cursor, statement, parameters, context, many):
    meter = _meter.get()
    if meter is not None:
        meter[1] += perf_counter_ns() - context._bench_start


def summarize(samples):
    counts = Counter(s["status"] for s in samples)
    return dict(requests=len(samples), errors=len(samples)-counts["200"], statuses=dict(counts),
                sql_per_request=round(sum(s["calls"] for s in samples)/len(samples), 2),
                sql_ms_per_request=round(sum(s["sql_ms"] for s in samples)/len(samples), 4),
                **distribution(s["ms"] for s in samples))


def tick(i):
    return dict(symbol="INFY", price=135000 + i % 7, volume=50)


async def request(client, route, key, index):
    meter = [0, 0]
    marker = _meter.set(meter)
    start = perf_counter_ns()
    try:
        if route == "tick":
            response = await client.post(API + "/tick", json=tick(index),
                                         headers={"Idempotency-Key": key})
        else:
            response = await client.get(PATHS[route])
        status = str(response.status_code)
        elapsed = perf_counter_ns() - start
        if status == "200":
            body = response.json()
            if not valid_response(route, body):
                status = "invalid"
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        status = "invalid"
        elapsed = perf_counter_ns() - start
    finally:
        _meter.reset(marker)
    return dict(route=route, status=status, ms=elapsed/1e6, calls=meter[0], sql_ms=meter[1]/1e6)


def valid_response(route, body):
    if route == "tick":
        return body["accepted"] is True and body["replayed"] is False and body["receipt"]["action"] == "tick"
    if route == "portfolio":
        return body["mode"] == "paper" and body["account"]["integrity"]["ok"]
    if route == "cases":
        return body["simulated"] is True and not body["error"]
    if route == "events":
        return bool(body["items"]) and all(item["integrity"] for item in body["items"])
    return body["source"] == "demo" and not body["outbox"]["counts"]["dead"]


async def batch(client, clients, count, routes, tag):
    # Closed loop. Each task issues one request at a time. No queue per request.
    indices = iter(range(count))
    samples = []

    async def worker():
        for i in indices:
            route = routes[i % len(routes)]
            samples.append(await request(client, route, f"{tag}-{i}", i))

    start, cpu = perf_counter_ns(), process_time()
    await asyncio.gather(*(worker() for _ in range(min(clients, count))))
    return samples, (perf_counter_ns()-start)/1e9, process_time()-cpu


def verify(app, store, expected, publications, replayed):
    """Wait for durable indexing outside the timing window and verify independent replays."""
    service, outbox = app.state.intelligence, app.state.outbox
    service.scan()
    audit = service.monitor.audit()
    ledger = store.reconcile()
    deadline = monotonic() + 60
    while True:
        q = outbox.overview()
        if q["counts"]["delivered"] == q["total"] or q["counts"]["dead"] or monotonic() >= deadline:
            break
        sleep(.1)
    account = store.read()
    cash = account["account"]["summary"]["cash"]
    actual = account["revision"]
    return dict(writes=actual == expected, ledger=ledger["ok"] and ledger["revision"] == actual,
                surveillance=audit["ok"] and audit["revision"] == actual,
                outbox=(q["total"] == q["indexed"] == q["counts"]["delivered"] == publications + actual),
                cash=q["cash"]["paper"] == cash and cash < store.cash, idempotency=replayed)


async def stage(backend, clients, requests, warmup, profile):
    with sandbox(backend) as engine:
        event.listen(engine, "before_cursor_execute", _before)
        event.listen(engine, "after_cursor_execute", _after)
        store = PaperStore(engine, clock=lambda: STAMP)
        app = create_app(store=store, run_dashboard=False, bus=EventBus("bench", url=""),
                         run_close_worker=False, run_risk_worker=False, run_experiment_worker=False)
        async with app.router.lifespan_context(app):
            # Stop simulated depth changes, leave surveillance and delivery running.
            app.state.exchange.close()
            initial = app.state.outbox.overview()["total"]
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                         trust_env=False) as client:
                start = (await client.get(API)).raise_for_status().json()
                client.headers["X-Edge-CSRF"] = start["csrf"]
                order = dict(symbol="INFY", side="BUY", qty=1, kind="MARKET")
                headers = {"Idempotency-Key": "seed-order"}
                seed = await client.post(API + "/order", json=order, headers=headers)
                seed.raise_for_status()
                routes = PROFILES[profile]
                warm, _, _ = await batch(client, clients, warmup, routes, "warm")
                if any(s["status"] != "200" for s in warm):
                    raise RuntimeError("Warm-up failed. No measurements are valid.")
                data, seconds, cpu = await batch(client, clients, requests, routes, "run")
                retry = await client.post(API + "/order", json=order, headers=headers)
                repeated = retry.status_code == 200 and retry.json()["replayed"] is True
                expected = 1 + sum(s["route"] == "tick" for s in warm + data)
                checks = await asyncio.to_thread(verify, app, store, expected, initial, repeated)
                summary = summarize(data)
                return dict(clients=clients, seconds=round(seconds, 6), cpu_seconds=round(cpu, 4),
                            rps=round(len(data)/seconds, 2), checks=checks, **summary,
                            routes={r: summarize([s for s in data if s["route"] == r])
                                    for r in routes if any(s["route"] == r for s in data)})


def failures(result, max_p95_ms=None, min_rps=None):
    problems = [name for name, ok in result["checks"].items() if not ok]
    if result["errors"]:
        problems.append("requests")
    if max_p95_ms is not None and result["p95_ms"] > max_p95_ms:
        problems.append("p95")
    if min_rps is not None and result["rps"] < min_rps:
        problems.append("throughput")
    return problems


def run(*, backend="sqlite", clients=(1, 4, 8), requests=120, warmup=10, profile="mixed",
        rows=10_000, max_p95_ms=None, min_rps=None):
    if not (1 <= len(clients) <= 6 and len(set(clients)) == len(clients) and
            all(type(c) is int and 1 <= c <= 32 for c in clients)):
        raise ValueError("Choose up to six distinct client counts between 1 and 32.")
    if profile not in PROFILES or backend not in ("sqlite", "postgresql"):
        raise ValueError("Select a local database and one of the predefined workloads.")
    if not (max(clients) <= requests <= 5000 and 0 <= warmup <= 200 and requests >= len(PROFILES[profile])):
        raise ValueError("Use enough requests for every client and route, up to 5000. Warm-up range is 0–200.")
    for value in (min_rps, max_p95_ms):
        if value is not None and (not isfinite(value) or value <= 0):
            raise ValueError("Performance budgets must be finite and positive.")
    queries = compare(backend, rows)
    stages = []
    for count in clients:
        result = asyncio.run(stage(backend, count, requests, warmup, profile))
        result["failures"] = failures(result, max_p95_ms, min_rps)
        stages.append(result)
    return dict(schema="edge-benchmark-1", completed=datetime.now(timezone.utc).isoformat(),
                backend=backend, python=platform.python_version(), os=platform.system(),
                transport="ASGI", profile=profile, warmup=warmup, stages=stages, database=queries,
                budgets=dict(max_p95_ms=max_p95_ms, min_rps=min_rps),
                passed=not any(s["failures"] for s in stages))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run isolated, in-process paper API and SQL benchmarks.")
    parser.add_argument("--backend", choices=("sqlite", "postgresql"), default="sqlite")
    parser.add_argument("--profile", choices=tuple(PROFILES), default="mixed")
    parser.add_argument("--clients", type=int, nargs="+", default=[1, 4, 8])
    parser.add_argument("--requests", type=int, default=120, help="measured requests per stage")
    parser.add_argument("--warmup", type=int, default=10, help="untimed requests per stage")
    parser.add_argument("--rows", type=int, default=10000, help="rows in each SQL fixture table")
    parser.add_argument("--max-p95-ms", type=float)
    parser.add_argument("--min-rps", type=float)
    parser.add_argument("--output", type=Path, help="new JSON file to open in System health")
    args = vars(parser.parse_args(argv))
    path = args.pop("output")
    if path and (path.suffix.lower() != ".json" or path.exists()):
        parser.error("Choose a new .json report path.")
    try:
        report = run(**args)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"{report['backend']} / {report['profile']} / ASGI (in-process), timings in ms")
    print("Clients   Runs     RPS      P50      P95      P99   Errors   Checks")
    for s in report["stages"]:
        print(f"{s['clients']:7} {s['requests']:6} {s['rps']:7.2f} {s['p50_ms']:8.2f} "
              f"{s['p95_ms']:8.2f} {s['p99_ms']:8.2f} {s['errors']:8}   "
              f"{', '.join(s['failures']) or 'passed'}")
    for q in report["database"]["comparisons"]:
        print(f"{q['query']} median {q['before']['p50_ms']:.4f} to {q['after']['p50_ms']:.4f} ms "
              f"({q['returned']} identical rows)")
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as out:
            json.dump(report, out, allow_nan=False, indent=2)
            out.write("\n")
        print("Report saved to", path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
