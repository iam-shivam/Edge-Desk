"""Deterministic paper FIX clearing. Signed INR is in paise, securities in whole shares."""
from collections import Counter
from datetime import datetime, timezone
from itertools import groupby
from math import gcd

from edgedesk.settlement import posttrade
from edgedesk.trading import fix_wire, oms_core
from edgedesk.trading.fix_broker import MARKS
from edgedesk.trading.fix_recovery import ExecutionMonitor

OPENING = oms_core.view(oms_core.new_account())["summary"]["cash"]
FAILURES = ("Cash unavailable", "Securities unavailable", "Settlement outage")


class Inconsistent(ValueError):
    """A source event or a stored journal cannot be reconciled."""


def add(*legs):
    amounts = Counter()
    for leg in legs:
        amounts.update(leg)
    return {k: v for k, v in sorted(amounts.items()) if v}


def opposite(leg):
    return {k: -v for k, v in leg.items()}


def amount(event):
    if event["event"] == "H":
        return {}
    units = event["qty"] * (1 if event["side"] == "1" else -1)
    return {event["symbol"]: units, "INR": -units * event["price"]}


def decode(frame, sequence, matches):
    """Validate venue identity, sequence and cash fields against independent matcher records."""
    raw = frame.encode("ascii")
    tags = fix_wire.decode(raw)
    monitor = ExecutionMonitor()
    monitor.observe(raw)
    key = tags.get(17)
    if ((tags[49], tags[56], int(tags[34])) != ("VENUE", "DROP", sequence)
            or not key or key not in matches or monitor.reports.get(key) != matches[key]):
        raise Inconsistent("Drop copy differs from venue execution or expected sequence.")
    timestamp = datetime.strptime(tags[52][:17], "%Y%m%d-%H:%M:%S").replace(tzinfo=timezone.utc)
    return dict(action="execution", cursor=sequence, execution=key, event=tags[150],
                ref=tags.get(19), day=timestamp.astimezone(oms_core.IST).date().isoformat(),
                side=tags[54], symbol=tags[55], order=tags[37], qty=int(tags[32]),
                price=matches[key]["price"])


def net(rows):
    """Synthetic members face the clearing house. Only the desk leg receives deliveries."""
    desk = add(*(row["delta"] for row in rows))
    members = {"Desk": desk}
    for row in rows:
        member = row["member"]
        members[member] = add(members.get(member, {}), opposite(row["delta"]))
    if add(*members.values()):
        raise Inconsistent("Member obligations do not balance.")
    return dict(due=rows[0]["due"], executions=[r["execution"] for r in rows],
                gross=sum(abs(r["delta"].get("INR", 0)) for r in rows), total=desk, members=members)


class Clearing:
    """Replay one owner and one FIX epoch. The caller owns transactions and deduplication."""

    def __init__(self):
        self.active = {}
        self.seen = set()
        self.executions = []
        self.batches = []
        self.ledger = []
        self.holidays = []
        self.cutoff = ""
        self.delivered = {}

    def due(self, day):
        return posttrade.due(day, self.holidays)

    def execution(self, event):
        key, kind, ref = event["execution"], event["event"], event["ref"]
        if (event["cursor"] != len(self.executions) + 1 or key in self.seen
                or kind not in ("F", "G", "H") or event["side"] not in ("1", "2")
                or event["symbol"] not in MARKS or event["qty"] <= 0 or event["price"] <= 0):
            raise Inconsistent("Invalid execution or cursor.")
        previous = self.active.get(ref)
        if kind == "F":
            if ref is not None:
                raise Inconsistent("New fill cannot refer to a previous execution.")
            member = "Dealer A" if event["cursor"] % 2 else "Dealer B"
        else:
            if not previous or any(previous[k] != event[k] for k in ("order", "symbol", "side")):
                raise Inconsistent("Invalid or superseded execution reference.")
            if kind == "H" and amount(previous) != amount(dict(event, event="F")):
                raise Inconsistent("Reversal differs from the active execution.")
            member = previous["member"]
        # A correction to an unlocked trade follows its original trade date. A locked
        # batch is immutable; only the signed difference goes to the next open cycle.
        open_chain = previous and previous["batch"] is None
        basis = previous["basis"] if open_chain else max(event["day"], self.cutoff)
        delta = add(amount(event), opposite(amount(previous)) if previous else {})
        row = dict(event, member=member, delta=delta, batch=None, basis=basis, due=self.due(basis))
        if previous:
            del self.active[ref]
        if kind != "H":
            self.active[key] = row
        self.seen.add(key)
        self.executions.append(row)
        return dict(execution=key, member=member, delta=delta, due=row["due"])

    def pending(self):
        rows = sorted((r for r in self.executions if r["batch"] is None), key=lambda r: r["due"])
        return [net(list(items)) for _, items in groupby(rows, key=lambda r: r["due"])]

    @property
    def current(self):
        if self.batches and self.batches[-1]["remaining"]:
            return self.batches[-1]
        return None

    def calendar(self, holidays):
        days = sorted({posttrade.iso(day) for day in holidays})
        if days == self.holidays:
            raise ValueError("The calendar is unchanged.")
        if any(d <= self.cutoff for d in set(days).symmetric_difference(self.holidays)):
            raise ValueError("Locked dates cannot be changed.")
        self.holidays = days
        for row in self.executions:
            if row["batch"] is None:
                row["due"] = self.due(row["basis"])
        return dict(holidays=days, pending=[p["due"] for p in self.pending()])

    def lock(self, due):
        queue = self.pending()
        if self.current or not queue or queue[0]["due"] != due:
            raise ValueError("Lock the earliest open date after completing the current batch.")
        number = len(self.batches) + 1
        batch = dict(queue[0], id=number, remaining=queue[0]["total"],
                     status="LOCKED" if queue[0]["total"] else "NETTED")
        for row in self.executions:
            if row["batch"] is None and row["due"] == due:
                row["batch"] = number
        self.batches.append(batch)
        self.cutoff = max(self.cutoff, due)
        return dict(batch=number, due=due, total=batch["total"], count=len(batch["executions"]),
                    status=batch["status"])

    def deliver(self, cmd):
        batch = self.current
        if not batch or cmd["batch"] != batch["id"]:
            raise ValueError("Choose the current incomplete batch.")
        day = posttrade.iso(cmd["day"])
        if day < self.cutoff or not posttrade.business(day, self.holidays):
            raise ValueError("Use a working day on or after the batch and last processing date.")
        remaining = batch["remaining"]
        reason = cmd.get("reason")
        if cmd["action"] == "fail":
            if reason not in FAILURES:
                raise ValueError("Choose a simulated failure reason.")
            move = {}
        else:
            percent = cmd["percent"]
            if not 1 <= percent <= 100:
                raise ValueError("Choose 1 to 100 percent of the outstanding amount.")
            # Move only complete baskets. Never debit half the cash for three out of seven
            # shares. Any fraction of a paise is left for the final delivery.
            quantities = [abs(v) for k, v in remaining.items() if k != "INR"]
            baskets = gcd(*quantities) if quantities else 100
            count = baskets * percent // 100
            move = {k: (1 if v > 0 else -1) * (abs(v) * count // baskets)
                    for k, v in remaining.items()}
            if not all(move.values()):
                raise ValueError("Choose a larger percentage to move a whole basket and at least one paise per cash leg.")
            balances = add({"INR": OPENING}, self.delivered, move)
            if any(value < 0 for value in balances.values()):
                reason = "Cash unavailable" if balances.get("INR", 0) < 0 else "Securities unavailable"
                move = {}
        # Both legs move in a single posting or neither moves. No update to the broker.
        self.delivered = add(self.delivered, move)
        batch["remaining"] = add(remaining, opposite(move))
        batch["status"] = "FAILED" if reason else "PARTIAL" if batch["remaining"] else "SETTLED"
        self.cutoff = day
        # Overdue unlocked buckets keep their contractual date. The clock cannot move back.
        entry = dict(batch=batch["id"], day=day, status=batch["status"], reason=reason,
                     desk=move, house=opposite(move), remaining=batch["remaining"])
        self.ledger.append(entry)
        return entry

    def apply(self, event):
        kind = event["action"]
        if kind == "execution":
            return self.execution(event)
        if kind == "calendar":
            return self.calendar(event["holidays"])
        if kind == "lock":
            return self.lock(event["due"])
        if kind in ("deliver", "fail"):
            return self.deliver(event)
        raise ValueError("Unknown clearing action.")

    def report(self, today):
        queue = self.pending()
        outstanding = add(*(p["total"] for p in queue), *(b["remaining"] for b in self.batches))
        effective = add(*(amount(e) for e in self.active.values()))
        settled = add(*(entry["desk"] for entry in self.ledger))
        difference = add(effective, opposite(outstanding), opposite(settled))
        if (difference or settled != self.delivered
                or any(add(e["house"], e["desk"]) for e in self.ledger)):
            raise Inconsistent("Effective fills differ from settled and outstanding balances.")
        day = max(self.cutoff, today)
        if not posttrade.business(day, self.holidays):
            day = posttrade.due(day, self.holidays)
        return dict(cursor=len(self.executions), active=len(self.active), pending=queue,
                    batches=self.batches, executions=self.executions, ledger=self.ledger,
                    holidays=self.holidays, cutoff=self.cutoff, today=today, processing_day=day,
                    balances=add({"INR": OPENING}, settled), outstanding=outstanding, settled=settled,
                    audit=dict(ok=True, effective=effective, difference=difference))


def example():
    """Read-only dashboard fixture with two dealers and a partly delivered net obligation."""
    book = Clearing()
    for seq, side, qty, price in ((1, "1", 100, 10000), (2, "2", 40, 10100)):
        book.execution(dict(action="execution", cursor=seq, execution=f"E{seq:06}", side=side,
                            order=f"O{seq:06}", day="2026-12-18", symbol="INFY", event="F",
                            ref=None, qty=qty, price=price))
    book.lock("2026-12-21")
    book.apply(dict(action="deliver", batch=1, day="2026-12-21", percent=50))
    return dict(mode="paper", archived=False, archives=[], blocked=False, revision=4,
                **book.report("2026-12-21"))
