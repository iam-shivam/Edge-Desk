"""Exercise a real process exit on a new temporary SQLite file only."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock

from edgedesk.paths import ROOT
from edgedesk.trading.exchange import Exchange
from edgedesk.trading.paper_store import PaperStore, database_engine, transaction

DRILL = Lock()
EXIT = 73
TICKET = dict(symbol="INFY", side="BUY", kind="MARKET", qty=8, tif="FOK")
KEY = "recovery-test"


def child(path):
    # This executable cannot attach the deliberate crash to an existing book.
    with path.open("xb"):
        pass
    book = PaperStore(database_engine(path))
    book.start()
    venue = Exchange(book)
    venue.watch("INFY", 1)
    venue.advance()
    result = venue.submit(KEY, TICKET)
    if not result["accepted"]:
        raise RuntimeError("Fixture order rejected.")
    # The transaction has committed but no client acknowledgement is sent.
    os._exit(EXIT)


def run():
    if not DRILL.acquire(blocking=False):
        raise RuntimeError("A recovery drill is already running.")
    try:
        with TemporaryDirectory(prefix="edge-drill-") as folder:
            path = Path(folder) / "sandbox.sqlite3"
            env = {k:v for k,v in os.environ.items() if not k.startswith("EDGE_")}
            p = subprocess.run([sys.executable, "-B", "-m", "edgedesk.diagnostics.check_exchange",
                                "--child", str(path)], cwd=ROOT, env=env, timeout=90,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            if p.returncode != EXIT:
                raise RuntimeError("The isolated child exited before the commit point.")
            book = PaperStore(database_engine(path))
            try:
                book.start()
                with transaction(book.engine) as db:
                    row = book._row(db, True)
                    stats = book.depth.recover(db, row["snapshot"], "INFY")
                before = book.read()
                duplicate = Exchange(book).submit(KEY, TICKET)
                report = book.reconcile()
                after = book.read()
                o = after["account"]["orders"][0]
                debit = book.cash - after["account"]["summary"]["cash"]
                fills = duplicate["receipt"]["trades"]
                ok = (before == after and report["ok"] and after["revision"] == 1
                      and duplicate["replayed"] and stats["through"] == duplicate["frame"]["cursor"]
                      and o["filled"] == TICKET["qty"] and debit == o["value"]
                      and debit == sum(f["price"]*f["qty"] for f in fills))
                return dict(ok=ok, isolated=True, child_exit=EXIT, fills=len(fills),
                            shares=o["filled"], debit=debit, retry_recognized=duplicate["replayed"],
                            revision=after["revision"], postings=report["postings"], recovery=stats)
            finally:
                book.engine.dispose()
    finally:
        DRILL.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        child(args.child)
    result = run()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
