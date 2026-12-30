"""Compare two trusted Edge Desk commits on private books and gate a paper release."""
import argparse
from contextlib import contextmanager
import json
import math
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import BadZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy import release
from edgedesk.operations.canary import (
    BUDGET, FIELDS, FORMAT, REASONS, SIZE, STEPS, over_budget, read_report, routed, timing, validate,
)

BASELINE = "3762777e6f93972081942df553990e327b18827b"
WORKER = Path(__file__).with_name("shadow_worker.py")


class Unavailable(Exception):
    """Worker failed, timed out or broke the versioned response contract."""


class Gate(Exception):
    def __init__(self, reason, difference=None):
        self.reason, self.difference = reason, difference


def exchange(process, replies, request, timeout):
    if request is not None:
        process.stdin.write(release.encode(request) + b"\n")
        process.stdin.flush()
    try:
        line = replies.get(timeout=timeout)
        if not line or len(line) > 16384 or not line.endswith(b"\n"):
            raise Unavailable()
        answer = json.loads(line)
        if not isinstance(answer, dict):
            raise Unavailable()
        return answer
    except (Empty, ValueError) as exc:
        raise Unavailable() from exc


@contextmanager
def worker(directory, files):
    """Separate OS process and database for each revision. No inherited Edge Desk settings."""
    app = directory/"app"
    app.mkdir(parents=True)
    for name, content in files.items():
        target = app/name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(content)
    replies = Queue(maxsize=2)
    with subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(WORKER)],
                          cwd=app, env=release.environment(), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        def read():
            while True:
                line = process.stdout.readline(16385)
                if replies.full():
                    return
                replies.put_nowait(line)
                if not line:
                    return

        reader = Thread(target=read, daemon=True)
        reader.start()
        try:
            if exchange(process, replies, None, 150) != {"ready": True}:
                raise Unavailable()
            yield lambda request: exchange(process, replies, request, 45)
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            reader.join(timeout=5)


def instructions(stage):
    """The selected primary's order ID drives cancellation. Retries retain the original key."""
    for batch, symbol in enumerate(("INFY", "RELIANCE")):
        base = stage*SIZE + batch*10
        price = 100_000 + stage*500 + batch*1000

        def tick(p, volume):
            return dict(action="tick", symbol=symbol, price=p, volume=volume)

        def order(side, qty):
            return dict(action="order", symbol=symbol, kind="MARKET", side=side, qty=qty)

        buy = order("BUY", 3)
        for i, command in enumerate([
            tick(price, 1), buy, buy, tick(price+50, 3), order("SELL", 1),
            dict(order("BUY", 2), kind="LIMIT", price=price-100),
            dict(action="cancel"), order("SELL", 3), tick(price-125, 10), order("SELL", 2)
        ], 1):
            key = base+i-(i == 3)
            yield dict(type="command", index=base+i, key=f"shadow-{key}", command=command)


def parity(a, b, audit=False):
    for field in FIELDS:
        if field in a or field in b:
            if field not in a or field not in b or type(a[field]) is not type(b[field]):
                raise Unavailable()
            if a[field] != b[field]:
                raise Gate("financial", dict(field=field, baseline=a[field], candidate=b[field]))
    expected = ({"ok","revision","postings","fills","executions","brokerage","fees","net_cash","charge_lines"}
                if audit else {"ms","accepted","replayed","revision","receipt","order_id","ok","cash","reserved",
                               "equity","realized","unrealized","positions","orders","ledger","summary"})
    if set(a) != expected or set(b) != expected:
        raise Unavailable()


def check_decision(reply, index, side):
    step = (index-1) % 10 + 1
    retries = (index-1)//10 + int(step >= 3)
    if (reply["ok"] is not True or reply["accepted"] is not (step != 8)
            or reply["replayed"] is not (step == 3) or reply["revision"] != index-retries):
        raise Gate(side)
    if step == 10:
        pnl = -(index//10)*300
        if (reply["cash"] != 10_000_000+pnl or reply["equity"] != reply["cash"]
                or reply["realized"] != pnl or reply["reserved"] or reply["unrealized"]):
            raise Gate(side)


def stage_test(i, stage, a, b):
    samples = [[], []]
    workers = (a, b)
    pending = None
    try:
        for request in instructions(i):
            if request["command"]["action"] == "cancel":
                request["command"]["order_id"] = pending
            primary = int(routed(request["index"], STEPS[i]))
            answers = [None, None]
            # Dispatch to the selected worker first. Only its answer drives the client.
            for side in (primary, 1-primary):
                reply = workers[side](request)
                delay = reply["ms"]
                if type(delay) not in (float, int) or not math.isfinite(delay) or not 0 <= delay <= 1_000_000:
                    raise Unavailable()
                answers[side] = reply
            for k in (0, 1):
                samples[k].append(answers[k]["ms"])
            stage["checked"] += 1
            stage["primary"] += primary
            check_decision(answers[0], request["index"], "baseline")
            parity(*answers)
            check_decision(answers[1], request["index"], "candidate")
            if request["command"].get("kind") == "LIMIT":
                pending = answers[primary]["order_id"]
        left, right = (w({"type":"audit"}) for w in workers)
        parity(left, right, audit=True)
        if (left["ok"] is not True or left["fills"] != (i+1)*8 or left["revision"] != (i+1)*18
                or left["postings"] != (i+1)*20+1 or not 0 < left["brokerage"] <= left["fees"]
                or left["net_cash"]+left["fees"] != answers[0]["realized"]):
            raise Gate("baseline")
        stage["audit"] = {k:left[k] for k in ("fills","postings","brokerage","fees")}
        stage["audit"].update({k:answers[0][k] for k in ("cash","realized")})
    finally:
        stage.update(baseline=timing(samples[0]), candidate=timing(samples[1]))
    metric = over_budget(stage["baseline"], stage["candidate"])
    if metric:
        raise Gate("latency", dict(field=metric, baseline=stage["baseline"][metric],
                                   candidate=stage["candidate"][metric]))
    stage["status"] = "passed"


def evaluate(baseline, candidate, pair, slot=None):
    report = dict(format=FORMAT, time=release.now(), baseline=baseline, candidate=candidate,
                  decision="HOLD", reason="unavailable", applied=False, slot=slot, traffic=0,
                  stages=[], budget=dict(BUDGET), difference=None)
    def start(weight):
        item = dict(weight=weight, checked=0, primary=0, status="failed",
                    audit=None, baseline=timing([]), candidate=timing([]))
        report["stages"].append(item)
        return item

    stage = start(0)
    try:
        with pair() as (a, b):
            for i, weight in enumerate(STEPS):
                if i:
                    stage = start(weight)
                stage_test(i, stage, a, b)
        report.update(decision="PROMOTE", reason="clean", traffic=100)
    except Gate as failure:
        report.update(reason=failure.reason, difference=failure.difference,
                      decision="HOLD" if failure.reason == "baseline" else "ROLLBACK")
    except (Unavailable, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        stage["status"] = "failed"
    return validate(report)


def run(directory, baseline=BASELINE, *, package=None, receipt=None, root=None, expected=None):
    release.need(bool(package) == bool(receipt), "Supply both candidate package and receipt.")
    release.need(bool(root) == bool(expected), "Promotion requires an explicit staging root and active slot.")
    if root:
        current = release.state(root)
        release.need(not release.governed(root, current),
                     "For governed roots, compare without --promote and submit a signed request.")
        active = current["active"]
        release.need(active and active["slot"] == expected, "Select the current staging slot first.")
        a_path, a_sha = root/"packages"/(active["sha256"]+".zip"), active["sha256"]
    else:
        a_path = directory/"baseline.zip"
        a_sha = release.build(a_path, revision=baseline)["sha256"]
    b_path = directory/"candidate.zip"
    fresh = release.build(b_path)
    if package:
        release.need(fresh == json.loads(receipt.read_bytes()), "Receipt differs from committed HEAD.")
        b_path = package
    a, a_files, _ = release.read_bundle(a_path, a_sha)
    b, b_files, _ = release.read_bundle(b_path, fresh["sha256"])
    release.need(a["commit"] != b["commit"], "Select two different reviewed Git commits.")
    if root:
        release.need(a["commit"] == active["commit"], "Baseline metadata mismatch.")

    @contextmanager
    def pair():
        with worker(directory/"baseline", a_files) as left, worker(directory/"candidate", b_files) as right:
            yield left, right

    report = evaluate(dict(commit=a["commit"], sha256=a_sha),
                      dict(commit=b["commit"], sha256=fresh["sha256"]), pair, expected)
    if root and report["decision"] == "PROMOTE":
        try:
            result = release.switch(root, b_path, fresh["sha256"], commit=b["commit"],
                                    expected=expected, expected_sha=a_sha, isolated=active["isolated"])
        except (release.Refused, OSError):
            report.update(decision="HOLD", reason="switch", traffic=0)
        else:
            report.update(applied=True, slot=result["active"]["slot"])
    return validate(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", help="Full trusted baseline commit, defaults to Phase 3K.2.")
    parser.add_argument("--bundle", type=Path, help="Exact CI candidate package from HEAD.")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--promote", type=Path, metavar="STAGING_ROOT",
                        help="Opt into changing a stopped, managed local paper instance if all checks pass.")
    parser.add_argument("--expected", help="Current staging slot required for promotion.")
    parser.add_argument("--output", type=Path, help="Fresh report path. Default updates local/canary.json.")
    args = parser.parse_args()
    if args.promote and (args.baseline or args.output):
        parser.error("Promotion uses the selected slot as baseline and writes its own staging report.")
    root = args.promote.resolve() if args.promote else None
    output = args.output or (root or ROOT/"local")/"canary.json"
    try:
        if args.output:
            release.need(not output.exists(), "Choose a fresh report path.")
        else:
            read_report(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="edge-canary-") as temp:
            report = run(Path(temp), args.baseline or BASELINE, package=args.bundle, receipt=args.receipt,
                         root=root, expected=args.expected)
        release.save(output, report)
    except (release.Refused, OSError, ValueError, TypeError, KeyError, BadZipFile,
            subprocess.SubprocessError) as exc:
        parser.exit(2, (str(exc) if isinstance(exc, release.Refused) else
                        "Cannot verify release inputs, Git history or output directory.")+"\n")
    print(report["decision"], REASONS[report["reason"]], "Applied" if report["applied"] else "No switch")
    for s in report["stages"]:
        print(f'{s["weight"]}%  {s["status"]}  {s["checked"]} compared, {s["primary"]} candidate primary')
    return 0 if report["decision"] == "PROMOTE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
