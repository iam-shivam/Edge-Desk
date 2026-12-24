"""Offline operations drill in a new disposable SQLite file.

Run python -B check_operations.py --requests 12 --concurrency 2 in the Paper
Desk environment. Set --requests 0 for crash recovery alone. Only the spawned
consumer exits abruptly. No service, external feed or existing account is used.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from math import ceil
import multiprocessing
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time

from edgedesk.settlement.approval_store import ApprovalStore
from edgedesk.accounts.identity_store import IdentityStore
from edgedesk.operations.observability import set_actor, span
from edgedesk.operations.outbox import Outbox
from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.settlement.posttrade_store import PostTradeStore

DAY = datetime.fromisoformat("2025-02-14T10:20:00+05:30")
PAISE = 50_000
LEASE = 30
CRASH = 73


def _require(test, message):
    if not test:
        raise RuntimeError(message)


def _stores(engine):
    paper = PaperStore(engine, source="demo", clock=lambda: DAY)
    paper.start()
    settlement = PostTradeStore(engine, "demo")
    settlement.start()
    return paper, settlement


def _consumer(engine, epoch):
    box = Outbox(engine, "demo", clock=lambda: epoch, lease_seconds=LEASE)
    box.start()
    return box


def _approve(paper, settlement):
    """A distinct reviewer executes a proposed adjustment in the shared transaction."""
    identities = IdentityStore(paper.engine, "demo", secrets.token_bytes(32))
    identities.start()
    first, second = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    identities.bootstrap("maker", first)
    maker = identities.login("maker", first)["user"]
    identities.create(maker, "checker", second, "risk")
    checker = identities.login("checker", second)["user"]
    approvals = ApprovalStore(paper.engine, "demo")
    approvals.start()
    context = paper, settlement, identities
    initial = settlement.read(paper)
    params = {k:initial[k] for k in ("revision", "version", "as_of")}
    command = dict(operation="adjust", revision=params["revision"], version=params["version"],
                   payload=dict(params, amount=PAISE, reason="Simulated credit for the recovery drill"))
    with span():
        set_actor(maker["username"])
        proposal = approvals.propose(*context, maker["id"], "draft", command)["item"]
    _require(settlement.read(paper)["version"] == initial["version"], "Proposal posted before approval")
    decision = (checker["id"], "approve", proposal["id"], "approve")
    with span() as trace:
        set_actor(checker["username"])
        receipt = approvals.decide(*context, *decision)
        _require(receipt["item"]["status"] == "APPROVED", "Adjustment was not approved")
        duplicate = approvals.decide(*context, *decision)
        _require(duplicate["replayed"] and duplicate["item"] == receipt["item"], "Approval retry changed")
    return trace


def _crash_child(path, epoch, event_id):
    _require(multiprocessing.parent_process() is not None, "Only the disposable worker may exit")
    box = _consumer(database_engine(path), epoch)
    claim = box.claim()
    _require(claim and claim.event_id == event_id, "Unexpected event at the crash boundary")
    _require(box.project(claim), "Could not commit the audit projection")
    # The SQL transaction above is durable. Simulate process loss before ack().
    os._exit(CRASH)


def _interrupt(path, epoch, event_id):
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_child, args=(path, epoch, event_id))
    process.start()
    try:
        process.join(timeout=180)
        _require(process.exitcode == CRASH, f"Unexpected consumer exit code {process.exitcode}")
    finally:
        if process.is_alive():
            process.terminate()
            process.join()
        process.close()


def _drain(box):
    # At most one pass per outstanding row. Do not silently loop over retries.
    for _ in range(box.overview()["total"]):
        if not box.process_one():
            break


def _prepare(path):
    engine = database_engine(path)
    try:
        paper, settlement = _stores(engine)
        before = paper.read()
        trace = _approve(paper, settlement)
        epoch = time.time()
        box = _consumer(engine, epoch)
        facts = box.list_events(kind="settlement.adjust")["items"]
        _require(len(facts) == 1 and facts[0]["trace_id"] == trace, "Expected one traced adjustment")
        target = facts[0]
        # Acknowledge earlier events, including genesis and the pending proposal.
        for item in reversed(box.list_events()["items"]):
            if item["sequence"] >= target["sequence"]:
                break
            _require(box.process_one(), "Could not process an earlier event")
        _require(box.overview()["cash"]["settlement"] == 0, "Settlement indexed too early")
        return before, epoch, target["event_id"]
    finally:
        engine.dispose()


def _verify(paper, settlement, box, initial_cash):
    delivery = settlement.read(paper)
    balances = delivery["summary"]
    stats = box.overview()
    _require(delivery["audit"]["ok"] and paper.reconcile()["ok"], "Ledger reconciliation failed")
    _require(balances["adjustments"] == PAISE and balances["settled_cash"] == initial_cash + PAISE
             and delivery["version"] == 1, "Expected exactly one settlement adjustment")
    _require(stats["cash"] == {"paper":initial_cash, "settlement":PAISE},
             "Indexed cash disagrees with the ledgers")
    _require(stats["total"] == stats["indexed"] == stats["counts"]["delivered"],
             "Some events were not delivered and indexed exactly once")
    return stats


def _recover(engine, epoch, event_id):
    box = _consumer(engine, epoch)
    abandoned = box.detail(event_id)
    _require(abandoned["status"] == "processing" and abandoned["indexed"]
             and abandoned["deliveries"] == 0 and box.overview()["cash"]["settlement"] == PAISE,
             "The crash missed the interval between projection and acknowledgement")
    _drain(box)
    _require(box.detail(event_id)["status"] == "processing", "An unexpired lease was stolen")
    restarted = _consumer(engine, epoch + LEASE + 1)
    claim = restarted.claim()
    _require(claim and claim.event_id == event_id and claim.attempts == 2, "Lease not reclaimed")
    _require(restarted.project(claim) and restarted.ack(claim), "Recovered delivery failed")
    replay = (event_id, "maker", "Verify an already delivered credit")
    _require(not restarted.replay(*replay, key="verify")["replayed"], "Replay was not scheduled")
    _require(restarted.process_one(), "Replay failed")
    _require(restarted.replay(*replay, key="verify")["replayed"], "Replay command was not idempotent")
    final = restarted.detail(event_id)
    _require(final["recoveries"] == 1 and final["total_attempts"] == 3 and final["duplicates"] == 2
             and final["status"] == "delivered" and final["deliveries"] == 2,
             "Unexpected delivery history after recovery and replay")
    return restarted, final


def _timings(samples):
    ordered = sorted(samples)
    return {f"p{q}_ms":ordered[ceil(len(ordered)*q/100)-1]*1000 for q in (50,95)}


def _measure(paper, settlement, initial_cash, requests, concurrency):
    # Return to a real clock. The timings below use perf_counter, never lease time.
    box = Outbox(paper.engine, "demo")
    box.start()
    before = box.overview()
    revision = paper.read()["revision"]
    writes, deliveries, traces = [], [], set()

    def submit(i):
        tick = dict(action="tick", symbol="INFY", price=170000+i, volume=20)
        with span() as trace:
            started = time.perf_counter()
            receipt = paper.submit(f"tick-{i}", tick)
            finished = time.perf_counter()
            _require(receipt["accepted"] and not receipt["replayed"], "Expected a new paper tick")
            return trace, finished-started

    # One consumer drains one event per completed submit while producer threads run.
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        start = time.perf_counter()
        futures = [pool.submit(submit, i) for i in range(requests)]
        for future in as_completed(futures):
            trace, latency = future.result()
            traces.add(trace)
            writes.append(latency)
            began = time.perf_counter()
            _require(box.process_one(), "No event for committed tick")
            deliveries.append(time.perf_counter()-began)
        elapsed = time.perf_counter()-start
    events = box.list_events(after=before["cursor"], limit=100, kind="paper.tick")["items"]
    _require(len(events) == requests == len(traces) and {e["trace_id"] for e in events} == traces,
             "Trace correlation failed")
    _require(paper.read()["revision"] == revision + requests, "Unexpected paper revision")
    after = _verify(paper, settlement, box, initial_cash)
    _require(after["total"] == before["total"] + requests and after["duplicates"] == before["duplicates"],
             "Lost or repeated an event during the benchmark")
    return dict(requests=requests, concurrency=concurrency, elapsed=elapsed, throughput=requests/elapsed,
                submit=_timings(writes), consume=_timings(deliveries))


def run(requests=12, concurrency=2):
    if type(requests) is not int or not 0 <= requests <= 100:
        raise ValueError("Use 0 to 100 requests.")
    if type(concurrency) is not int or not 1 <= concurrency <= 8:
        raise ValueError("Use 1 to 8 producer threads.")
    with TemporaryDirectory(prefix="edge-operations-") as folder:
        path = Path(folder) / "operations.sqlite3"
        before, epoch, event_id = _prepare(path)
        _interrupt(path, epoch, event_id)
        engine = database_engine(path)
        try:
            paper, settlement = _stores(engine)
            box, event = _recover(engine, epoch, event_id)
            _require(paper.read() == before, "The adjustment changed the paper trading account")
            initial = before["account"]["summary"]["cash"]
            stats = _verify(paper, settlement, box, initial)
            result = dict(recoveries=event["recoveries"], duplicates=event["duplicates"],
                          adjustment=stats["cash"]["settlement"], initial=initial, benchmark=None)
            if requests:
                result["benchmark"] = _measure(paper, settlement, initial, requests, min(requests, concurrency))
            return result
        finally:
            engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=12, help="0 to 100 simulated ticks, default 12")
    parser.add_argument("--concurrency", type=int, default=2, help="1 to 8 submit threads, default 2")
    args = parser.parse_args()
    try:
        result = run(args.requests, args.concurrency)
    except ValueError as exc:
        parser.error(str(exc))
    print("Temporary SQLite. One user proposed a simulated settlement credit and another approved it.")
    print(f"Consumer exited after indexing and before ack. Reclaimed {result['recoveries']} expired lease.")
    print(f"Recovery and manual replay verified {result['duplicates']} duplicate deliveries.")
    print(f"Settlement change +INR {result['adjustment']/100:,.2f} once. Paper cash "
          f"INR {result['initial']/100:,.2f} unchanged. Both ledgers reconciled.")
    data = result["benchmark"]
    if data:
        print(f"Direct SQLite calls, {data['requests']} ticks, up to {data['concurrency']} producers, "
              f"one consumer. {data['elapsed']:.3f}s through final ack, {data['throughput']:.2f} ticks/s.")
        for label, key in (("Submit", "submit"), ("Claim + project + ack", "consume")):
            print(f"{label} p50 {data[key]['p50_ms']:.3f} ms, p95 {data[key]['p95_ms']:.3f} ms.")
        print("All tick traces matched. All events delivered. Both ledgers reconciled after load.")
    print("Temporary database removed.")


if __name__ == "__main__":
    main()
