"""Deterministic paper-account signals. Scores prioritize human review only."""
from collections import defaultdict, deque
from datetime import datetime
from statistics import median

from edgedesk.trading import anomaly

VERSION = 1
RULES = {
    "SIZE": (68, "Order size outlier", "A manual submission reached at least 10 shares and 6× the prior median order size."),
    "ANOMALY": (70, "Unusual activity", "A local Isolation Forest flagged an unusual combination of order features."),
    "SELF_CROSS": (90, "Blocked self-cross", "The matching engine refused an order against own resting interest."),
    "SPOOFING": (95, "Possible spoofing", "A large unfilled quote was pulled within 10 seconds after an opposite-side execution."),
    "ROUND_TRIP": (80, "Rapid round trips", "Six alternating manual executions returned to flat net flow within 60 seconds and a 10 bp price range."),
    "LAYERING": (85, "Possible layering", "Three overlapping same-side orders near the touch at distinct prices were quickly withdrawn."),
    "VOLUME": (75, "Execution size spike", "Executed shares reached at least 10 and 4× the prior median across 5–20 active revisions."),
    "CANCEL": (65, "Rapid cancellations", "At least four quick cancellations and 80% of placements withdrawn within one minute."),
    "REJECTIONS": (55, "Repeated rejections", "Five manual submissions were rejected within 60 seconds."),
}
TRANSITIONS = {"OPEN": ("REVIEW",), "REVIEW": ("ESCALATED", "DISMISSED"),
               "ESCALATED": ("CLOSED",), "CLOSED": (), "DISMISSED": ()}


def rules_for(policy):
    """Use the actual settings in both the active legend and frozen case evidence."""
    rules = RULES.copy()
    seconds = policy["fast_seconds"]
    for name, reason in {
        "SPOOFING": f"An unfilled near-touch order was cancelled within {seconds}s of placement after an opposite fill. Its size was at least 3× the displayed best size.",
        "LAYERING": f"Three overlapping same-side orders at distinct near-touch prices were withdrawn within {seconds}s of placement.",
        "CANCEL": f"At least four cancellations within {seconds}s each and 80% of placements withdrawn in a minute.",
        "REJECTIONS": f"{policy['rejections']} manual submissions were rejected within 60 seconds.",
        "VOLUME": f"Executed shares reached at least 10 and {policy['volume_multiple']}× the preceding median across 5–20 active revisions.",
        "ANOMALY": f"The local Isolation Forest scored this submission at or above the {policy['cutoff']} point cutoff.",
    }.items():
        rules[name] = (*RULES[name][:2], reason)
    return rules


def detect(events, fills, *, state=None, policies=()):
    """Fold a contiguous batch into a JSON checkpoint. Replays use the same code."""
    if state is None:
        state = {}
    volume = defaultdict(list)
    for f in fills:
        volume[f["revision"]].append(f)
    def restore(name, size=None):
        windows = defaultdict(lambda: deque(maxlen=size))
        for key, rows in state.get(name, {}).items():
            windows[key].extend(rows)
        return windows
    pending, found = {int(k):v for k,v in state.get("pending", {}).items()}, []
    placed, cancels, rejects = (restore(k) for k in ("placed", "cancels", "rejects"))
    executed = restore("executed", 20)
    manual_flow = restore("manual_flow", 6)
    latest_fill = state.setdefault("latest_fill", {})
    last = state.setdefault("last", {})
    profile = state.setdefault("profile", {})
    version, policy = 1, anomaly.DEFAULTS
    future = iter(policies)
    change = next(future, None)

    def flag(rule, symbol, evidence, **facts):
        score, label, reason = rules_for(policy)[rule]
        # Suppress repeated bursts on the same symbol, but keep every prevented cross.
        key = rule + ":" + symbol
        if rule != "SELF_CROSS" and key in last and 0 <= now - last[key] < 60:
            return
        last[key] = now
        found.append(dict(id=f"v{VERSION}-{rev}-{rule}", revision=rev, at=at, rule=rule,
                          symbol=symbol, score=score, status="OPEN", version=0,
                          evidence=dict(model=VERSION, policy=version, label=label, reason=reason,
                                        facts=facts, events=list(evidence))))
        return found[-1]

    def recent(window):
        while window and now - window[0]["time"] > 60:
            window.popleft()
        return [r for r in window if 0 <= now - r["time"] <= 60]

    for event in events:
        rev, at, cmd = event["revision"], event["at"], event["command"]
        if not rev:
            continue
        now = datetime.fromisoformat(at).timestamp()
        while change and change["effective"] <= rev:
            version, policy = change["version"], change["config"]
            change = next(future, None)
        sample = anomaly.observe(profile, dict(event, time=now), policy)
        if sample and sample["large"]:
            flag("SIZE", cmd["symbol"], [sample], quantity=sample["qty"],
                 median=sample["graph"]["median_qty"], multiple=sample["features"]["Size multiple"])
        if sample and sample["hit"]:
            case = flag("ANOMALY", cmd["symbol"], [sample], score_value=sample["score"],
                        threshold=sample["cutoff"], detector=sample["model"])
            if case:
                case["evidence"]["explanation"] = sample["reasons"]
        receipt = event["receipt"]
        action = cmd["action"]
        symbol = cmd.get("symbol")
        if action == "cancel" and event["accepted"]:
            order = pending.pop(cmd["order_id"], None)
            if not order or order["filled"] or not 0 <= now - order["time"] <= policy["fast_seconds"]:
                continue
            symbol = order["symbol"]
            row = dict(order, time=now, cancel_revision=rev, cancelled=at,
                       seconds=round(now-order["time"], 3))
            cancels[symbol].append(row)
            orders = recent(placed[symbol])
            fast = [c for c in recent(cancels[symbol]) if now - c["start"] <= 60]
            if len(fast) >= 4 and len(fast)*5 >= len(orders)*4:
                flag("CANCEL", symbol, fast[-10:], cancelled=len(fast), placements=len(orders))
            if row["near"]:
                opposite = latest_fill.get(symbol + (":SELL" if row["side"] == "BUY" else ":BUY"))
                if (opposite and opposite["revision"] > row["revision"]
                        and row["start"] <= opposite["time"] <= now
                        and row["qty"] >= 3 * row["displayed"]):
                    flag("SPOOFING", symbol, [row, opposite], side=row["side"],
                         quoted=row["qty"], displayed=row["displayed"], withdrawn_seconds=row["seconds"])
                # All original orders must have coexisted before the first cancellation.
                levels = {}
                for c in reversed(fast):
                    if (c["near"] and c["side"] == row["side"] and
                            c["cancel_revision"] > row["revision"] and
                            c["revision"] < min((x["cancel_revision"] for x in levels.values()),
                                                default=rev)):
                        levels.setdefault(c["price"], c)
                        if len(levels) == 3:
                            group = list(levels.values())
                            if max(x["revision"] for x in group) < min(x["cancel_revision"] for x in group):
                                flag("LAYERING", symbol, group, side=row["side"], levels=3)
                            break
            continue

        manual = action in ("order", "exchange") and not cmd.get("flow") and not cmd.get("parent_id")
        if manual:
            row = dict(revision=rev, at=at, time=now, symbol=symbol, side=cmd["side"],
                       price=cmd.get("price"), qty=cmd["qty"], order_id=receipt.get("order_id"))
            if not event["accepted"]:
                message = receipt["message"]
                if message.startswith("This would match your own order."):
                    flag("SELF_CROSS", symbol, [row], outcome="Prevented before execution")
                rejects[symbol].append(row)
                recent_rejects = recent(rejects[symbol])
                if len(recent_rejects) >= policy["rejections"]:
                    flag("REJECTIONS", symbol, recent_rejects[-policy["rejections"]:], attempts=len(recent_rejects))
                continue
            if cmd.get("replace_id"):
                pending.pop(cmd["replace_id"], None)
            if cmd["kind"] == "LIMIT" and cmd.get("tif", "GTC") == "GTC":
                prices = [p for _, side, p, _ in cmd.get("market", {}).get("lots", [])
                          if side == cmd["side"]]
                best = (max if cmd["side"] == "BUY" else min)(prices, default=None)
                near = bool(best and abs(best-row["price"])*10000 <= best*10)
                displayed = sum(q for _, side, p, q in cmd.get("market", {}).get("lots", [])
                                if side == cmd["side"] and p == best)
                posted = dict(row, near=near, touch=best, displayed=displayed, filled=0, start=now)
                pending[row["order_id"]] = posted
                placed[symbol].append(dict(time=now))
                recent(placed[symbol])

        if rev in volume:
            for f in volume[rev]:
                if f["order_id"] in pending:
                    pending[f["order_id"]]["filled"] += f["qty"]
            for sym in {f["symbol"] for f in volume[rev]}:
                group = [f for f in volume[rev] if f["symbol"] == sym]
                qty = sum(f["qty"] for f in group)
                history = executed[sym]
                row = dict(revision=rev, at=at, qty=qty, fills=[f["id"] for f in group])
                if len(history) >= 5:
                    typical = median(r["qty"] for r in history)
                    if qty >= max(10, typical * policy["volume_multiple"]):
                        flag("VOLUME", sym, [*history, row], baseline=typical, executed=qty,
                             multiple=round(qty/typical, 2))
                history.append(row)
                if manual and sym == symbol:
                    # Require an execution on the incoming order itself. Synthetic
                    # flow and a resting order filled on a later tick do not count.
                    own = [f for f in group if f["order_id"] == receipt.get("order_id")]
                    if not own or not all("amount" in f for f in own):
                        continue
                    qty = sum(f["qty"] for f in own)
                    side = cmd["side"]
                    fill = dict(revision=rev, at=at, time=now, side=side, qty=qty,
                                order_id=receipt["order_id"], fills=[f["id"] for f in own],
                                price=sum(f["amount"] for f in own)/qty)
                    latest_fill[sym + ":" + side] = fill
                    sequence = manual_flow[sym]
                    sequence.append(fill)
                    if len(sequence) < 6 or not all(0 <= now-f["time"] <= 60 for f in sequence):
                        continue
                    low, high = min(f["price"] for f in sequence), max(f["price"] for f in sequence)
                    if (all(sequence[i]["side"] != sequence[i-1]["side"] for i in range(1,6))
                            and sum(f["qty"] if f["side"]=="BUY" else -f["qty"] for f in sequence)==0
                            and 10000*(high-low) <= 10*low):
                        flag("ROUND_TRIP", sym, sequence, turnover=sum(f["qty"] for f in sequence),
                             range_bp=round(10000*(high-low)/low, 3))
    if events:
        end = datetime.fromisoformat(events[-1]["at"]).timestamp()
        state["pending"] = {str(k):v for k,v in pending.items()
                            if not v["filled"] and end-v["time"] <= 30}
        for key, data in (("placed",placed), ("cancels",cancels), ("rejects",rejects),
                          ("executed",executed), ("manual_flow",manual_flow)):
            state[key] = {k:list(v) if key in ("executed","manual_flow") else
                          [r for r in v if end-r["time"] <= 60] for k,v in data.items()}
    return found
