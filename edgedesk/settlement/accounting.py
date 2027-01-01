"""Business-date and knowledge-time accounting for a single simulated FIX session."""
from datetime import date, datetime, time, timezone
from edgedesk.settlement import lifecycle
from edgedesk.settlement.clearing import Clearing, OPENING, add, amount, opposite, Inconsistent
from edgedesk.trading import fix_lifecycle, oms_core

IST = oms_core.IST
BALANCES = ("settled_cash", "cash", "cost", "market", "realized", "unrealized", "equity",
            "initial", "reserved", "available")


def close_time(day):
    return datetime.combine(date.fromisoformat(day), time.max, IST).astimezone(
        timezone.utc).isoformat(timespec="microseconds")


def ist_day(stamp):
    return datetime.fromisoformat(stamp).astimezone(IST).date().isoformat()


def facts(rows, boundaries):
    """Attach one business date and one committed knowledge cut to each fact."""
    roots, result = {}, []
    for cut in boundaries:
        for row in rows[len(result):cut["seq"]]:
            envelope = row["envelope"]
            kind, data = envelope["kind"], envelope["data"]
            cmd = data.get("command", {})
            root = None
            if kind in ("fill", "correction", "bust"):
                root, day = roots[cmd["ref"]] if cmd["ref"] else (cmd["execution"], cmd["day"])
                roots[cmd["execution"]] = (root, day)
            elif kind in ("deliver", "fail"):
                day = cmd["day"]
            elif kind == "lock":
                day = cmd["due"]
            else:
                day = ist_day(row["created"])
            date.fromisoformat(day)
            result.append(dict(seq=row["seq"], through=cut["seq"], recorded=cut["recorded"],
                               day=day, root=root, kind=kind, data=data))
    return result


def as_of(entries, day, through):
    """Corrections restate economics on the original trade date. Cash moves on delivery."""
    state = lifecycle.empty()
    for fact in entries:
        if fact["through"] > through:
            break
        if fact["day"] > day:
            continue
        data, kind = fact["data"], fact["kind"]
        if kind == "broker":
            state.update(orders=data["orders"], marks=data["marks"])
        elif kind in ("fill", "correction", "bust"):
            command = data["command"]
            state["records"][command["execution"]] = command
        elif kind == "deliver":
            state["settled"] = add(state["settled"], data["result"]["desk"])
    active = fix_lifecycle.active(state["records"])
    state["traded"] = add(*(amount(state["records"][key]) for key in active.values()))
    state["outstanding"] = add(state["traded"], opposite(state["settled"]))
    report = lifecycle.risk_view(state)
    risk = report["risk"]
    totals = dict(risk, cash=OPENING + state["traded"].get("INR", 0),
                  settled_cash=report["settled_cash"],
                  cost=sum(pos["cost"] for pos in report["positions"].values()))
    return dict(day=day, through=through, totals=totals, positions=report["positions"],
                settled=state["settled"], outstanding=state["outstanding"], marks=state["marks"])


def compare(entries, day, through):
    before = as_of(entries, day, through)
    latest = as_of(entries, day, entries[-1]["through"] if entries else 0)
    delta = {k:latest["totals"][k] - before["totals"][k] for k in BALANCES}
    changes = []
    for e in entries:
        if e["day"] > day or e["through"] <= through:
            continue
        data = e["data"]
        movement = data.get("result", {}).get("delta", data.get("result", {}).get("desk", {}))
        changes.append(dict(seq=e["seq"], recorded=e["recorded"], effective=e["day"], kind=e["kind"],
                            root=e["root"], movement=movement,
                            execution=data.get("command", {}).get("execution")))
    return dict(original=before, revised=latest, delta=delta, changes=changes)


def ledger_ok(state):
    """Verify all simulated debit/credit pairs and tie balances to orders and holdings."""
    if not state["journal"] or not oms_core.view(state)["integrity"]["ok"]:
        return False
    balances = {}
    for index, posting in enumerate(state["journal"], 1):
        debit, credit, value = (posting[k] for k in ("debit", "credit", "amount"))
        if (posting["id"] != index or debit == credit or type(value) is not int or value <= 0):
            return False
        balances = add(balances, {debit:value, credit:-value})
    return sum(balances.values()) == 0 and balances.get(oms_core.CAPITAL) == -OPENING


def check_deliveries(entries):
    """Reprice each clearing receipt and its batch membership from source commands."""
    engine = Clearing()
    seen = set()
    for e in entries:
        if e["kind"] == "broker":
            continue
        data = e["data"]
        cmd, rev = data["command"], data["revision"]
        if rev in seen or rev != len(seen)+1:
            raise Inconsistent("Duplicate or missing posting.")
        seen.add(rev)
        expected = engine.apply(cmd)
        if data["result"] != expected:
            raise Inconsistent("Receipt differs from deterministic clearing.")
        if e["kind"] == "lock" and engine.batches[-1]["executions"] != data["members"]:
            raise Inconsistent("Batch membership differs.")
        if e["kind"] in ("deliver", "fail") and add(expected["desk"], expected["house"]):
            raise Inconsistent("Delivery legs do not offset.")
    return engine.delivered


def example():
    """Recorded offline example. A late price correction leaves the prior delivery intact."""
    def command(kind, day, **values):
        return dict(action=kind, day=day, **values)

    order = dict(id="P000001", client="C00002", symbol="INFY", side="1", qty=40,
                 filled=40, price=10000, status="FILLED")
    first = "2026-12-18"
    day = "2026-12-21"
    later = "2026-12-22"
    trade = dict(order=order["id"], side="1", symbol=order["symbol"], qty=40)
    engine, rows, boundaries = Clearing(), [], []

    def append(envelope, when, cut=True):
        at = when+"T06:00:00.000000+00:00"
        rows.append(dict(seq=len(rows)+1, envelope=envelope, created=at))
        if cut:
            boundaries.append(dict(seq=len(rows), recorded=at, legacy=False))

    append(dict(version=1, kind="broker", data=dict(orders={order["id"]:order},
                                                     marks=dict(lifecycle.MARKS))), first, False)
    commands = [
        command("execution", first, event="F", execution="E000001", ref=None, cursor=1, price=10000, **trade),
        dict(action="lock", due=day),
        command("deliver", day, batch=1, percent=100),
        command("execution", later, event="G", execution="E000002", ref="E000001", cursor=2, price=9995, **trade)
    ]
    for index, cmd in enumerate(commands, 1):
        event = lifecycle.event_for(dict(event=cmd, receipt=engine.apply(cmd), revision=index))
        if cmd["action"] == "lock":
            event["data"]["members"] = engine.batches[-1]["executions"]
        append(event, cmd.get("day", day), index != 2)
    entries = facts(rows, boundaries)
    check_deliveries(entries)
    checks = dict.fromkeys(("events","checkpoint","boundaries","ledger","delivery","clearing",
                            "broker","balances","closes"), True)
    return dict(mode="paper", epoch="example1", archived=False, archives=[], day=day, tail=5,
                through=4, cuts=boundaries, status="OK", checks=checks, history=[],
                closes=[dict(day=day, through=4, created=boundaries[1]["recorded"], automatic=False)],
                last_scan=boundaries[-1]["recorded"], **compare(entries, day, 4))
