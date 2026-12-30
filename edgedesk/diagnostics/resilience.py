"""Run repeatable failures on new, disposable paper databases only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from edgedesk.market.research import IST
from edgedesk.operations import recovery
from edgedesk.operations.outbox import Outbox
from edgedesk.operations.recovery_control import RecoveryControl
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.streaming.stream_bus import EventBus
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction

ORDER = dict(action="order", symbol="INFY", qty=1, side="BUY", kind="MARKET")
STAMP = datetime(2025, 2, 14, 10, 30, tzinfo=IST)
FORMAT = "edgedesk-resilience-1"


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _blocked(operation):
    try:
        operation()
    except Conflict:
        return
    raise AssertionError("Expected a recovery or idempotency conflict")


@contextmanager
def _book(path, source="demo"):
    engine = database_engine(path)  # Explicit file, even when EDGE_PG_HOST is configured.
    try:
        book = PaperStore(engine, source, clock=lambda: STAMP)
        book.start()
        settlement = PostTradeStore(engine, source)
        settlement.start()
        queue = Outbox(engine, source)
        queue.start()
        yield book, queue, RecoveryControl(book, settlement, queue, team=True)
    finally:
        engine.dispose()


def _balanced(book, queue):
    _require(book.reconcile()["ok"], "Ledger replay disagrees")
    for _ in range(queue.overview()["total"]):
        if not queue.process_one():
            break
    stats = queue.overview()
    _require(stats["total"] == stats["indexed"] == stats["counts"]["delivered"],
             "Delivery index disagrees")
    _require(stats["cash"]["paper"] == book.read()["account"]["summary"]["cash"],
             "Cash disagrees with index")


def rollback(root):
    with _book(root / "fault.sqlite3") as (book, queue, _):
        before = book.read()

        def interrupt(conn, cursor, statement, *args):
            if statement.upper().startswith("UPDATE EDGE_PAPER_ACCOUNTS"):
                raise OperationalError("simulated disconnect", (), ConnectionError())

        event.listen(book.engine, "before_cursor_execute", interrupt)
        try:
            book.submit("cut", ORDER)
        except OperationalError:
            pass
        else:
            raise AssertionError("Write fault did not fire")
        finally:
            event.remove(book.engine, "before_cursor_execute", interrupt)
        _require(before == book.read() and queue.overview()["total"] == 1, "Partial commit")
        _require(book.submit("cut", ORDER)["accepted"], "Retry failed")
        _balanced(book, queue)
        return "Interrupted the transaction after publication. Retry committed once."


def duplicate(root):
    with _book(root / "race.sqlite3") as (book, queue, _):
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(lambda _:book.submit("same", ORDER), range(8)))
        _require(sum(not r["replayed"] for r in receipts) == 1 and book.read()["revision"] == 1,
                 "Expected exactly one committed revision")
        _require(all(r["accepted"] and r["receipt"] == receipts[0]["receipt"] for r in receipts),
                 "Conflicting acknowledgements")
        _blocked(lambda:book.submit("same", dict(ORDER, qty=2)))
        _balanced(book, queue)
        return "Eight submissions produced one order. A conflicting retry was refused."


def stale(root):
    with _book(root / "stale.sqlite3", "public") as (book, queue, _):
        before = book.read()["account"]["summary"]["cash"]
        tick = dict(action="tick", symbol="INFY", price=132000, volume=100,
                    bar="2025-02-14T09:30:00+05:30")
        _require(not book.submit("old", tick)["accepted"], "Stale tick accepted")
        _require(not book.submit("unpriced", ORDER)["accepted"], "Order used stale data")
        _require(book.read()["account"]["summary"]["cash"] == before, "Stale order affected cash")
        _require(book.submit("fresh", dict(tick, bar=STAMP.isoformat()))["accepted"], "Fresh tick rejected")
        _balanced(book, queue)
        return "Expired quotes blocked execution. A new bar restored pricing."


def mirror(root):
    # The bus instance has no usable network address. Replace only this instance's opener.
    bus = EventBus("disposable", url="simulated", capacity=3)
    try:
        with patch.object(bus, "_open", side_effect=ConnectionError("simulated")):
            for i in range(4):
                bus.publish(dict(key=str(i), type="account", revision=i))
            bus.pump()
        state, recent = bus.status(), bus.read(0)
        _require(state["errors"] == 1 and not state["connected"] and state["queued"] == 3
                 and state["dropped"] == 1 and recent["gap"]
                 and [x["revision"] for x in recent["events"]] == [1, 2, 3], "Mirror outage not isolated")
        return "Local events continued. The bounded queue reported one drop and a gap."
    finally:
        bus.close()


def lease(root):
    path = root / "worker.sqlite3"
    with _book(path) as (book, queue, _):
        queue.clock = lambda: 100.0
        _require(book.submit("lost", ORDER)["accepted"] and queue.process_one(), "Setup failed")
        claim = queue.claim()
        _require(claim and queue.project(claim), "No committed projection")
    with _book(path) as (book, queue, _):
        queue.clock = lambda: claim.lease_until + 1
        _require(not queue.ack(claim), "Expired lease acknowledged")
        _balanced(book, queue)
        _require(queue.overview()["duplicates"] == 1, "Worker did not deduplicate")
        return "Reopened the book after indexing without an acknowledgement. Cash matched."


def restore(root):
    with _book(root / "current.sqlite3") as (book, queue, control):
        _require(book.submit("before", ORDER)["accepted"], "Setup failed")
        reference = control.checkpoint()
        archive = recovery.backup(root / "current.sqlite3", directory=root / "vault")
    destination = root / "recovered"
    recovery.restore(archive, target=destination)
    with _book(destination / "current.sqlite3") as (book, queue, control):
        control.startup_hold()
        _blocked(lambda:book.submit("early", ORDER))
        _require(queue.claim() is None, "Paused worker dispatched")
        proposal = control.decide("maker", "v", "check", 1, "Match saved receipt", reference)
        _require(proposal["phase"] == "REVIEW", "Valid recovery blocked")
        _blocked(lambda:control.decide("maker", "self", "resume", 2, "Self approval"))
        result = control.decide("checker", "go", "resume", 2, "Independent review")
        _require(result["phase"] == "OPEN" and book.submit("before", ORDER)["replayed"],
                 "Retry or approval failed")
        _balanced(book, queue)
        return "Restored to a separate file. Independent review and idempotent retry passed."


def gap(root):
    with _book(root / "source.sqlite3") as (book, queue, control):
        _require(book.submit("first", ORDER)["accepted"], "First order failed")
        saved = recovery.backup(root / "source.sqlite3", directory=root / "vault")
        _require(book.submit("late", ORDER)["accepted"], "Second order failed")
        # The client retains the later acknowledgement outside the restore directory.
        receipt = control.checkpoint()
    recovery.restore(saved, target=root / "old")
    with _book(root / "old" / "source.sqlite3") as (book, queue, control):
        control.startup_hold()
        result = control.decide("maker", "a", "check", 1, "Compare stale book", receipt)
        diff = result["history"][0]["checks"]
        _require(result["phase"] == "BLOCKED" and diff["missing"] == 1
                 and diff["cash_delta_paise"] != 0 and "positions" in diff["differences"],
                 "An acknowledged trade disappeared undetected")
        _blocked(lambda:control.decide("checker", "b", "resume", 2, "Cannot approve"))
    with _book(root / "old" / "source.sqlite3") as (book, queue, control):
        _blocked(lambda:book.submit("late", ORDER))
        _require(queue.claim() is None and control.status()["phase"] == "BLOCKED",
                 "A restart bypassed the hold")
        return "One later fill was missing. Cash and positions differed. Restart stayed blocked."


def tamper(root):
    with _book(root / "damaged.sqlite3") as (book, queue, control):
        reference = control.checkpoint()
        control.decide("maker", "h", "hold", 0, "Pause for inspection", reference)
        control.decide("maker", "c", "check", 1, "Compare evidence")
        with transaction(book.engine) as db:
            db.execute(text("UPDATE edge_paper_postings SET amount=amount+1"))
        result = control.decide("checker", "r", "resume", 2, "Recheck on resume")
        _require(result["phase"] == "BLOCKED" and not queue.claim(), "Damaged ledger reopened")
        return "A posting changed after review. Final replay prevented resumption."


SCENARIOS = {
    "rollback": ("Database interruption", rollback),
    "duplicate": ("Concurrent duplicate orders", duplicate),
    "stale": ("Stale market data", stale),
    "mirror": ("Redis mirror outage", mirror),
    "lease": ("Interrupted delivery", lease),
    "restore": ("Verified restart", restore),
    "gap": ("Missing trade after restore", gap),
    "tamper": ("Ledger changed during review", tamper),
}


def run(max_seconds=None):
    if max_seconds is not None and (not math.isfinite(max_seconds) or max_seconds <= 0):
        raise ValueError("Expected a finite positive time budget.")
    results = []
    for name, (title, scenario) in SCENARIOS.items():
        start = monotonic()
        try:
            with TemporaryDirectory(prefix="edge-chaos-") as folder:
                detail = scenario(Path(folder))
            ok = True
        except Exception as exc:
            # CI artifacts and imported reports must never include raw connection errors.
            detail, ok = f"{type(exc).__name__} during {name}. Inspect this scenario in isolation.", False
        results.append(dict(id=name, title=title, ok=ok, detail=detail,
                            seconds=round(monotonic()-start, 4)))
    duration = round(sum(item["seconds"] for item in results), 4)
    passed = bool(results) and all(item["ok"] for item in results) and (
        max_seconds is None or duration <= max_seconds)
    return dict(format=FORMAT, simulated=True, finished=datetime.now(timezone.utc).isoformat(),
                results=results, seconds=duration, budget_seconds=max_seconds, passed=passed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new JSON file for Reliability centre")
    parser.add_argument("--max-seconds", type=float, help="optional budget for the entire suite")
    options = parser.parse_args(argv)
    if options.output and options.output.exists():
        parser.error("Choose an unused output filename.")
    try:
        report = run(options.max_seconds)
        if options.output:
            options.output.parent.mkdir(parents=True, exist_ok=True)
            with options.output.open("x", encoding="utf8") as f:
                json.dump(report, f, allow_nan=False, indent=2)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, allow_nan=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
