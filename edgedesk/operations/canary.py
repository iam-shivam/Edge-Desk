"""Financial parity, rollout policy and strict validation of portable paper release reports."""
from datetime import datetime
import json
import math
import re

FORMAT = "edge-canary-1"
STEPS = (0, 10, 50, 100)
SIZE = 20
# These budgets bound simulated store command time, excluding process startup and audits.
BUDGET = dict(p95_ms=250, p99_ms=1000, p95_factor=3, p99_factor=4)
METRICS = ("p95", "p99")
DECISIONS = ("PROMOTE", "ROLLBACK", "HOLD")
REASONS = {
    "clean": "All four stages passed.",
    "financial": "A financial or execution result differed.",
    "baseline": "The baseline failed an independent check.",
    "candidate": "The candidate failed an independent check.",
    "latency": "Candidate execution exceeded the latency budget.",
    "unavailable": "A worker, package or audit was unavailable.",
    "switch": "The release manager refused the switch. Check the current slot and recovery state.",
}
FIELDS = ("cash", "reserved", "equity", "realized", "unrealized", "positions", "orders", "ledger",
          "accepted", "replayed", "revision", "order_id", "receipt", "summary", "ok", "fills",
          "postings", "brokerage", "fees", "net_cash", "executions", "charge_lines", *METRICS)


def routed(index, weight):
    """One-based request index. Include market buys even at the first 10% step."""
    return (index - 2) % 10 < weight // 10


def timing(values):
    ordered = sorted(values)
    return {key: ordered[math.ceil(len(values)*p/100)-1] if values else 0
            for key, p in zip(METRICS, (95, 99))}


def over_budget(a, b):
    for metric in METRICS:
        if b[metric] > max(BUDGET[metric+"_ms"], a[metric]*BUDGET[metric+"_factor"]):
            return metric
    return None


def require(ok):
    if not ok:
        raise ValueError("Invalid paper canary report.")


def number(x):
    return type(x) in (float, int) and 0 <= x <= 1_000_000 and math.isfinite(x)


def hex_id(value, length):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{"+str(length)+"}", value)


def validate(data):
    """Reject malformed, contradictory or extra fields before exposing local evidence."""
    require(isinstance(data, dict) and set(data) == {
        "format", "time", "baseline", "candidate", "decision", "reason", "difference",
        "stages", "budget", "applied", "slot", "traffic"})
    require(data["format"] == FORMAT and isinstance(data["time"], str) and
            datetime.fromisoformat(data["time"]).tzinfo is not None)
    for release in (data["baseline"], data["candidate"]):
        require(isinstance(release, dict) and set(release) == {"commit","sha256"}
                and hex_id(release["commit"], 40) and hex_id(release["sha256"], 64))
    require(all(data["baseline"][k] != data["candidate"][k] for k in ("commit","sha256")))
    stages = data["stages"]
    decision, reason = data["decision"], data["reason"]
    require(decision in DECISIONS and reason in REASONS and data["budget"] == BUDGET)
    require(isinstance(stages, list) and 1 <= len(stages) <= len(STEPS))
    require(data["slot"] is None or hex_id(data["slot"], 32))
    require(type(data["applied"]) is bool and (not data["applied"] or
            (decision == "PROMOTE" and data["slot"] is not None)))
    require(type(data["traffic"]) is int and data["traffic"] == (100 if decision == "PROMOTE" else 0))
    for i, stage in enumerate(stages):
        require(isinstance(stage, dict) and set(stage) == {
            "weight","checked","primary","baseline","candidate","status","audit"})
        checked = stage["checked"]
        require(type(checked) is int and 0 <= checked <= SIZE and type(stage["weight"]) is int
                and stage["weight"] == STEPS[i])
        require(type(stage["primary"]) is int and stage["primary"] ==
                sum(routed(k, STEPS[i]) for k in range(1, checked+1)))
        for side in ("baseline","candidate"):
            stats = stage[side]
            require(isinstance(stats, dict) and set(stats) == set(METRICS)
                    and all(number(x) for x in stats.values()) and stats["p95"] <= stats["p99"])
        audit = stage["audit"]
        if audit is not None:
            require(isinstance(audit, dict) and set(audit) == {"fills","postings","brokerage","fees","cash","realized"})
            require(all(type(x) is int and abs(x) <= 10**12 for x in audit.values()))
            require(checked == SIZE and audit["fills"] == (i+1)*8 and audit["postings"] == (i+1)*20+1
                    and 0 < audit["brokerage"] <= audit["fees"]
                    and audit["realized"] == -(i+1)*600 and audit["cash"] == 10_000_000+audit["realized"])
        if stage["status"] == "passed":
            require(audit is not None and not over_budget(stage["baseline"], stage["candidate"]))
        else:
            require(stage["status"] == "failed" and i == len(stages)-1)
    passed = stages[-1]["status"] == "passed"
    require(passed == (reason in ("clean", "switch")) and (not passed or len(stages) == 4))
    require(reason != "switch" or data["slot"] is not None)
    require(reason != "latency" or stages[-1]["audit"] is not None)
    require(decision == ("PROMOTE" if reason == "clean" else
                         "ROLLBACK" if reason in ("financial", "candidate", "latency") else "HOLD"))
    delta = data["difference"]
    if reason in ("financial","latency"):
        require(isinstance(delta, dict) and set(delta) == {"field","baseline","candidate"})
        require(delta["field"] in FIELDS and delta["baseline"] != delta["candidate"])
        for key in ("baseline","candidate"):
            value = delta[key]
            require(value is None or type(value) is bool or hex_id(value, 64) or
                    (type(value) in (int,float) and abs(value) <= 10**12))
        if reason == "latency":
            field = over_budget(stages[-1]["baseline"], stages[-1]["candidate"])
            require(field and field == delta["field"] and
                    all(stages[-1][s][field] == delta[s] for s in ("baseline","candidate")))
    else:
        require(delta is None)
    return data


def read_report(path):
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_size > 65536:
        raise ValueError("Invalid paper canary file.")
    return validate(json.loads(path.read_bytes()))
