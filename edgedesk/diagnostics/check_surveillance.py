"""Run a reproducible surveillance recovery drill in disposable SQLite storage."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from edgedesk.market.research import IST
from edgedesk.trading.exchange import Exchange
from edgedesk.trading.intelligence_store import Intelligence
from edgedesk.trading.paper_store import PaperStore, database_engine


def exercise():
    with TemporaryDirectory() as folder:
        engine = database_engine(Path(folder) / "exercise.sqlite3")
        try:
            now = datetime(2026, 1, 5, 10, 0, tzinfo=IST)
            book = PaperStore(engine, clock=lambda:now)
            book.start()
            service = Intelligence(Exchange(book).hub)
            # Run deterministic boundaries with the normal worker loops stopped.
            service.start()
            service.close()
            for i in range(40):
                now += timedelta(seconds=20)
                book.submit(f"baseline-{i}", dict(action="order", kind="MARKET", symbol="INFY",
                                                  side="BUY" if (i//5)%2==0 else "SELL", qty=1))
            service.scan()
            for i in range(12):
                now += timedelta(seconds=1)
                book.submit(f"burst-{i}", dict(action="order", kind="MARKET", symbol="INFY",
                                              side="BUY", qty=999999))
            service.scan()
            stats = service.monitor.stats
            if stats["batch"] != 12:
                raise RuntimeError("Expected to consume exactly twelve new decisions.")
            start = perf_counter()
            audit = service.monitor.audit()
            elapsed = 1000*(perf_counter()-start)
            rows = service.inbox()["items"]
            if not audit["ok"] or not any(c["rule"]=="ANOMALY" and c["revision"]>40 for c in rows):
                raise RuntimeError("Unexpected model output or inconsistent case recovery.")
            return dict(simulated=True, replay_ms=round(elapsed, 2), audit=audit,
                        incremental=stats, alerts=[c["id"] for c in rows])
        finally:
            engine.dispose()


if __name__ == "__main__":
    print(json.dumps(exercise(), indent=2))
