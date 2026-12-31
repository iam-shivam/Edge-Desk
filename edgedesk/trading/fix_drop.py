"""Independent simulated venue drop copy and read-only marked exposure projection."""
from decimal import Decimal

from edgedesk.trading import fix_lifecycle as lifecycle, fix_wire as wire
from edgedesk.trading.fix_broker import MARKS, money


def encode_copy(broker, key, seq, sent_at=None):
    """This feed has its own sequence space. No broker wire bytes are copied."""
    record = broker.matches[key]
    order = next(o for o in broker.by_ticket.values() if o["id"] == record["order"])
    event = record.get("event","F")
    history = {k:v for k,v in broker.matches.items() if k <= key and v["order"] == order["id"]}
    effective = lifecycle.active(history)
    value = sum(history[k]["qty"]*history[k]["price"] for k in effective.values())
    cum = record["cumulative"]
    status = ("2" if cum==order["qty"] else "4" if event!="F" and order["status"]=="CANCELLED"
              else "1" if cum else "0")
    fields = {37:record["order"], 17:key, 150:event, 39:status, 55:record["symbol"],
              54:record["side"], 32:record["qty"], 31:money(record["price"]), 14:cum,
              151:0 if status=="4" else order["qty"]-cum,
              6:f"{Decimal(value)/(100*cum):.6f}" if cum else "0"}
    if event != "F":
        fields.update({19:record["ref"], 58:record["reason"]})
    return wire.encode("8",seq,fields,sender="VENUE",target="DROP",sent_at=sent_at)


def risk_view(broker, view, positions, problems):
    summary, limits = view["summary"], view["limits"]
    alerts, rows = [], []
    market = cost = 0

    def usage(name, amount, limit):
        bp = amount*10000//limit
        if bp >= 8000:
            alerts.append(dict(label=name, level="BREACH" if bp>=10000 else "WATCH",
                               amount=amount, limit=limit))
        return bp

    for symbol in MARKS:
        mark = broker.marks[symbol]
        shares = positions.get(symbol, {}).get("qty", 0)
        basis = positions.get(symbol, {}).get("cost", 0)
        value = shares*mark
        held = sum(o["reserved"] for o in broker.state["orders"] if o["symbol"]==symbol)
        market += value
        cost += basis
        rows.append(dict(symbol=symbol, mark=mark, qty=shares, market=value, reserved=held,
                         unrealized=value-basis, exposure=value+held,
                         usage=usage(symbol+" exposure",value+held,limits["max_symbol"])))
    equity = summary["cash"]+market
    gross = market+summary["reserved"]
    day_pnl = equity-summary["day_start"]
    gross_usage = usage("Gross exposure",gross,limits["max_gross"])
    loss_usage = usage("Day loss",max(0,-day_pnl),limits["daily_loss"])
    if problems:
        alerts.append(dict(label="Execution differences", level="BREAK", count=problems))
    level = ("BREAK" if problems else "BREACH" if any(a["level"]=="BREACH" for a in alerts)
             else "WATCH" if alerts else "NORMAL")
    return dict(level=level, gross=gross, equity=equity, day_pnl=day_pnl,
                realized=summary["realized"], unrealized=market-cost, rows=rows,
                gross_usage=gross_usage, loss_usage=loss_usage, alerts=alerts)


def monitoring(session, view):
    venue = session.broker.matches
    primary, copy = session.monitor, session.observer
    active = set(lifecycle.active(venue).values())
    history, problems, matched = [], [], 0
    for key in sorted(set(venue) | set(primary.reports) | set(copy.reports), reverse=True):
        row = venue.get(key) or primary.reports.get(key) or copy.reports[key]
        faults = []
        if key not in venue:
            faults.append("Unrecognized execution")
        for label, source in (("Broker", primary), ("Drop copy", copy)):
            if key in source.conflicts:
                faults.append(label+" conflict")
            elif key not in source.reports:
                faults.append(label+" missing")
            elif source.reports[key] != row:
                faults.append(label+" mismatch")
        if faults:
            problems.append(dict(execution=key, issues=faults))
        else:
            matched += 1
        history.append(dict(execution=key, active=key in active, event=row.get("event","F"),
                            ref=row.get("ref"), reason=row.get("reason"), order=row["order"],
                            symbol=row["symbol"], side=row["side"], price=row["price"], qty=row["qty"],
                            issues=faults))
    try:
        positions, realized = lifecycle.inventory(copy.reports)
    except (KeyError, ValueError):
        positions, realized = {}, None
    if positions != session.broker.state["positions"] or realized != view["summary"]["realized"]:
        problems.append(dict(execution="Portfolio", issues=["Drop copy and ledger differ"]))
        positions = session.broker.state["positions"]
    return dict(drop_copy=dict(sequence=len(session.copies), matched=matched, differences=problems,
                               events=history, active=len(active), duplicates=copy.duplicates),
                risk=risk_view(session.broker, view, positions, len(problems)))
