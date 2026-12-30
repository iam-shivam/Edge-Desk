"""Private JSON-lines adapter. Run with -I from the extracted, reviewed application tree."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sys
import time


def fingerprint(data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def work():
    app = Path.cwd()
    sys.path.insert(0, str(app))
    from edgedesk.trading.paper_store import PaperStore, database_engine
    from edgedesk.settlement import charges, trade_report
    from edgedesk.settlement.posttrade_store import PostTradeStore

    start = datetime.fromisoformat("2025-02-14T10:00:00+05:30")
    stamp = start
    engine = database_engine(app.parent/"shadow.sqlite3")
    try:
        book = PaperStore(engine, clock=lambda:stamp)
        book.start()
        settlement = PostTradeStore(engine, "demo")
        settlement.start()
        yield {"ready": True}
        for line in sys.stdin:
            request = json.loads(line)
            if request["type"] == "audit":
                audit = book.reconcile()
                report = settlement.read(book)
                fills = trade_report.executions(report, start.date().isoformat())
                costs = charges.calculate(fills, charges.presets()["intraday"])
                totals = costs["totals"]
                yield dict(ok=audit["ok"] and report["audit"]["ok"], revision=audit["revision"],
                           postings=audit["postings"], fills=len(fills), executions=fingerprint(fills),
                           brokerage=totals["brokerage"], fees=totals["total"], net_cash=totals["net_cash"],
                           charge_lines=fingerprint(costs))
                continue
            stamp = start + timedelta(seconds=request["index"])
            begin = time.perf_counter_ns()
            result = book.submit(request["key"], request["command"])
            duration = (time.perf_counter_ns()-begin)/1_000_000
            account = result["account"]
            summary = account["summary"]
            yield dict(ms=round(duration, 3), accepted=result["accepted"], replayed=result["replayed"],
                       revision=result["revision"], receipt=fingerprint(result["receipt"]),
                       order_id=result["receipt"].get("order_id"), ok=account["integrity"]["ok"],
                       cash=summary["cash"], reserved=summary["reserved"], equity=summary["equity"],
                       realized=summary["realized"], unrealized=summary["unrealized"],
                       positions=fingerprint(account["positions"]), orders=fingerprint(account["orders"]),
                       ledger=fingerprint(account["journal"]), summary=fingerprint(summary))
    finally:
        engine.dispose()


if __name__ == "__main__":
    # Reserve the original stdout for machine responses, even if application code prints.
    with redirect_stdout(sys.stderr):
        for item in work():
            print(json.dumps(item, allow_nan=False), file=sys.__stdout__, flush=True)
