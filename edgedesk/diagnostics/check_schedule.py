"""Crash after slice two commits. Resume a disposable SQLite parent and audit the result."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from edgedesk.paths import ROOT
from edgedesk.trading.exchange import Exchange
from edgedesk.trading.oms_core import IST
from edgedesk.trading.paper_store import PaperStore, database_engine

START = datetime(2026, 1, 5, 10, tzinfo=IST)
EXIT = 74


def _before_crash(path):
    # Exclusive creation prevents targeting an existing paper database.
    with path.open("xb"):
        pass
    now = START
    store = PaperStore(database_engine(path), clock=lambda:now)
    store.start()
    venue = Exchange(store)
    price = venue.snapshot("INFY")["anchor"]
    cmd = dict(op="start", symbol="INFY", qty=8, side="BUY", kind="LIMIT", strategy="TWAP",
               slots=4, interval=1, participation=20, clip=2, price=price+50)
    if not venue.schedule("crash-test", cmd)["accepted"]:
        raise RuntimeError("Could not reserve the trial order.")
    now += timedelta(seconds=1)
    venue.advance()
    # Publication happens after the SQL transaction has durably committed.
    venue._publish = lambda *_: os._exit(EXIT)
    now += timedelta(seconds=1)
    venue.advance()
    raise RuntimeError("No scheduled child was committed.")


def run():
    with TemporaryDirectory(prefix="edge-schedule-") as folder:
        path = Path(folder) / "trial.sqlite3"
        result = subprocess.run([sys.executable, "-B", "-m", "edgedesk.diagnostics.check_schedule",
                                 "--child", str(path)], cwd=ROOT, timeout=90,
                                env={k:v for k,v in os.environ.items() if not k.startswith("EDGE_")})
        if result.returncode != EXIT:
            raise RuntimeError("Fixture did not exit after committing slot two.")
        now = START + timedelta(seconds=2)
        store = PaperStore(database_engine(path), clock=lambda:now)
        venue = Exchange(store)
        try:
            store.start()
            venue.stop.set()  # Use manual ticks to keep the demonstration deterministic.
            venue.start()
            before = store.read()["account"]["orders"][-1]
            venue.advance()  # Retry at the identical timestamp.
            for _ in range(2):
                now += timedelta(seconds=1)
                venue.advance()
            account = store.read()["account"]
            p = account["orders"][-1]
            children = [r["order_id"] for r in p["timeline"]]
            audit = store.reconcile()
            debit = store.cash - account["summary"]["cash"]
            ok = (before["index"] == 2 and before["filled"] == 4 and children == [2,3,4,5]
                  and p["filled"] == 8 and p["status"] == "FILLED" and p["value"] == debit
                  and account["summary"]["reserved"] == 0 and audit["ok"])
            return dict(ok=ok, before_crash=before["filled"], filled=p["filled"],
                        children=children, debit_paise=debit, audit=audit)
        finally:
            venue.close()
            store.engine.dispose()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        _before_crash(Path(sys.argv[2]))
    report = run()
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
