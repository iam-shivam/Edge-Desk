"""Offline crash recovery demo for Phase 3E.

Run python -B check_recovery.py [--count 500] in the Paper Desk environment.
Both processes use the same disposable SQLite database. No quotes or accounts
are read from a running service. A controlled clock avoids sleeping for a lease.
"""
import argparse
from datetime import datetime
import multiprocessing
import os
from pathlib import Path
import tempfile
import time

from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.risk.risk_engine import calculate
from edgedesk.risk.risk_store import RiskStore, RiskWorker


AS_OF = datetime.fromisoformat("2026-01-06T15:30:00+05:30")
LEASE_SECONDS = 30
CRASH_CODE = 73


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fixture(version):
    """Every version has a different exposure, so stale reports are detectable."""
    call = dict(symbol="NIFTY", kind="CE", units=version, entry=218.21, spot=25000.,
                strike=25000., days=7., iv=15., rate=6., dividend=1.2, expiry="2026-01-13")
    return dict(as_of=AS_OF.isoformat(), cash=50000., costs=10., positions=[call],
                history=None, shock=dict(spot_pct=-5., iv_pp=3., days=1.))


def connect(engine, elapsed=0):
    store = RiskStore(engine, "demo", clock=lambda: AS_OF.timestamp() + elapsed,
                      lease_seconds=LEASE_SECONDS)
    store.start()
    return store


def crash_child(path):
    def interrupted(payload):
        calculate(payload)
        # Terminate only this spawned process, after claim and before completion.
        os._exit(CRASH_CODE)

    RiskWorker(connect(database_engine(path)), interrupted).run_once()


def interrupt(path):
    child = multiprocessing.get_context("spawn").Process(target=crash_child, args=(path,))
    child.start()
    try:
        child.join(timeout=180)
        require(child.exitcode == CRASH_CODE, f"Unexpected worker exit code {child.exitcode}")
    finally:
        if child.is_alive():
            child.terminate()
            child.join()
        child.close()


def drain(store, count):
    worker = RiskWorker(store, calculate)
    last_done = 0
    deadline = time.monotonic() + 120
    worker.start()
    try:
        while True:
            metrics = store.overview()["metrics"]
            require(not metrics["dead"], "A portfolio failed permanently.")
            done = metrics["done"]
            if done == count:
                break
            if done > last_done:
                if done // 100 > last_done // 100:
                    print(f"Recovered {done}/{count} reports.", flush=True)
                last_done = done
                deadline = time.monotonic() + 120
            require(worker.is_alive(), "Recovery worker stopped before draining the queue.")
            require(time.monotonic() < deadline, f"Recovery stalled at {done}/{count}.")
            time.sleep(.25)
    finally:
        worker.close()
    require(not worker.is_alive(), "Worker failed to shut down.")


def run(path, count):
    engine = database_engine(path)
    try:
        paper = PaperStore(engine, clock=lambda: AS_OF)
        paper.start()
        before = paper.read()
        queue = connect(engine)
        first = dict(portfolio_id=None, expected_version=0, name="Recovery demo", payload=fixture(1))
        receipt = queue.save("save-1", first)
        portfolio = receipt["portfolio_id"]
        jobs = [receipt["job_id"]]

        interrupt(path)
        abandoned = queue.detail(portfolio, 1)
        require(abandoned["status"] == "running" and abandoned["attempts"] == 1
                and abandoned["report"] is None, "The interruption missed the uncommitted report.")
        require(queue.claim() is None, "A live lease was stolen.")
        print("Worker exited after calculation. Its first lease still owns the unfinished job.", flush=True)

        for version in range(2, count + 1):
            command = dict(first, portfolio_id=portfolio, expected_version=version - 1,
                           payload=fixture(version))
            saved = queue.save(f"save-{version}", command)
            require(saved["version"] == version, f"Unexpected version at save {version}.")
            jobs.append(saved["job_id"])
        require(len(set(jobs)) == count, "Duplicate job ID.")
        print(f"Saved {count} versions with no worker. Advancing the test clock past expiry.", flush=True)

        recovered = connect(engine, LEASE_SECONDS + 1)
        drain(recovered, count)
        replay = recovered.save("save-1", first)
        require(replay["job_id"] == jobs[0], "Repeating the save created a new job.")
        metrics = recovered.overview()["metrics"]
        require(metrics["done"] == count and metrics["recoveries"] == 1
                and not any(metrics[s] for s in ("queued", "running", "retry", "dead")),
                "Unexpected final queue state.")
        for version, job in enumerate(jobs, 1):
            detail = recovered.detail(portfolio, version)
            payload = fixture(version)
            require(detail["job_id"] == job and detail["version"] == version
                    and detail["status"] == "done" and detail["attempts"] == (2 if version == 1 else 1)
                    and detail["payload"] == payload and detail["report"] == calculate(payload),
                    f"Recovery mismatch at version {version}.")
        require(paper.read() == before and paper.reconcile()["ok"], "Paper ledger changed.")
        print(f"Recovery passed with {count + 1} attempts, 1 recovered lease and {count} distinct reports.")
        print("All valuations reproduced. No gaps, duplicate reports or paper account changes.")
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=500, help="Number of versions (default 500)")
    args = parser.parse_args()
    if not 1 <= args.count <= 10000:
        parser.error("Choose 1 to 10000 versions.")
    with tempfile.TemporaryDirectory(prefix="edge-recovery-") as folder:
        run(Path(folder) / "recovery.sqlite3", args.count)


if __name__ == "__main__":
    main()
