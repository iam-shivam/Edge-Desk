"""One-command staging demonstration. Uses no running account, Docker or cloud credentials."""
import argparse
import gc
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from release import build, switch, state, need, Refused

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edgedesk.trading.paper_store import PaperStore, database_engine


def order(root, replay):
    slot = state(root)["active"]["slot"]
    engine = database_engine(root/"slots"/slot/"paper.sqlite3")
    try:
        book = PaperStore(engine)
        book.start()
        result = book.submit("rehearsal", dict(action="order", symbol="INFY", kind="MARKET", side="BUY", qty=1))
        need(result["accepted"] and result["replayed"] == replay and book.reconcile()["ok"],
             "Unexpected order receipt or unbalanced ledger.")
        return result["revision"], result["account"]["summary"]["cash"]
    finally:
        engine.dispose()


def rehearse(root, bundle=None, receipt=None):
    stage = root/"staging"
    first, second = root/"a.zip", root/"candidate.zip"
    a, b = build(first, "rehearsal-a"), build(second)
    if bundle:
        need(receipt and json.loads(receipt.read_bytes()) == b, "Receipt differs from the committed build.")
        need(bundle.read_bytes() == second.read_bytes(), "CI package differs from the committed build.")
        second = bundle
    old = switch(stage, first, a["sha256"])["active"]
    print("First candidate passed", flush=True)
    try:
        switch(stage, second, a["sha256"])
    except Refused as exc:
        need(str(exc) == "Artifact digest mismatch.", "Unexpected deployment failure.")
    else:
        raise Refused("A wrong digest passed.")
    need(state(stage)["active"] == old, "Failed candidate replaced the selected version.")
    current = switch(stage, second, b["sha256"], expected=old["slot"])["active"]
    before = order(stage, False)
    print("Second candidate passed. One paper order committed.", flush=True)
    report = switch(stage, expected=current["slot"])
    need(report["active"]["sha256"] == a["sha256"] and order(stage, True) == before,
         "Rollback lost a financial decision.")
    need(report["active"]["revision"] == 1, "Rollback changed the revision.")
    print("Rollback preserved cash and rejected duplicate execution.", flush=True)
    gc.collect()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bundle", type=Path, help="Rehearse this exact CI artifact against a fresh build.")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    if bool(args.bundle) != bool(args.receipt):
        parser.error("--bundle and --receipt must be used together")
    with TemporaryDirectory(prefix="edge-staging-") as directory:
        result = rehearse(Path(directory), args.bundle, args.receipt)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8") as f:
            json.dump(result, f, indent=2)
