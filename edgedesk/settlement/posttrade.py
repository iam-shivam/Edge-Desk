"""Simulated T+1 settlement and independent reconciliation in integer paise.

Paper orders, cash reservations and marks remain authoritative for the trading
account. A separate, append-only book records actual batches of delivered shares,
cash movements and explicit, hypothetical shareholder entitlements.
"""
from collections import Counter
from datetime import date, datetime, timedelta

from edgedesk.trading import oms_core
from edgedesk.trading import paper_seed
from edgedesk.settlement import statement_check


def iso(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value and 1900 <= day.year <= 9998:
            return value
    except (ValueError, TypeError):
        pass
    raise ValueError("Use an ISO date formatted YYYY-MM-DD.")


def business(day, holidays):
    return date.fromisoformat(day).weekday() < 5 and day not in holidays


def due(day, holidays):
    day = date.fromisoformat(day) + timedelta(days=1)
    while not business(day.isoformat(), holidays):
        day += timedelta(days=1)
    return day.isoformat()


def replay(row, events, postings, execute, *, checkpoint=None):
    """Recover individual partial fills from the authenticated account scope.

    A depth order can hit several makers at different prices. A sale may have
    two cash/inventory postings, so a posting is not itself a fill.
    """
    if checkpoint is None:
        if not events or events[0]["revision"] != 0:
            raise ValueError("Missing paper account opening event.")
        state = paper_seed.initialize(events[0]["command"], events[0]["at"])
        entries = [dict(p, revision=0) for p in state["journal"]]
        start, events = 1, events[1:]
    else:
        # Caller supplies a verified, disposable copy and only the new SQL rows.
        state, entries = checkpoint["snapshot"], []
        start = checkpoint["revision"] + 1
    fills, errors = [], []
    if len(events) != row["revision"] - start + 1:
        errors.append("Paper event count differs from account revision.")
    for rev, ev in enumerate(events, start):
        old = state["orders"]
        n = len(state["journal"])
        # oms_core.apply replaces each order on a successful command.
        try:
            result = execute(state, ev["command"], ev["at"])
            accepted = True
        except ValueError as exc:
            result = dict(action=ev["command"]["action"], message=str(exc))
            accepted = False
        if (ev["revision"], ev["accepted"], ev["receipt"]) != (rev, accepted, result):
            errors.append(f"Paper decision differs at revision {rev}.")
        if not accepted:
            continue
        realized = Counter()
        for item in state["journal"][n:]:
            entries.append(dict(item, revision=rev))
            if item["credit"] == oms_core.PNL:
                realized[item["order_id"]] += item["amount"]
            elif item["debit"] == oms_core.PNL:
                realized[item["order_id"]] -= item["amount"]
        if result["action"] == "exchange":
            trade_date = datetime.fromisoformat(ev["at"]).astimezone(oms_core.IST).date()
            for leg, trade in enumerate(result["trades"], 1):
                key = trade["order_id"]
                if not key:
                    continue  # A print between two synthetic participants.
                order = state["orders"][key-1]
                fills.append(dict(id=f"{rev}-{key}-{leg}", order_id=key, revision=rev,
                                  trade_date=trade_date.isoformat(), symbol=order["symbol"],
                                  side=order["side"], qty=trade["qty"], price=trade["price"],
                                  amount=trade["price"] * trade["qty"], realized=trade["realized"]))
            continue
        for i, order in enumerate(state["orders"]):
            qty = order["filled"] - (old[i]["filled"] if i < len(old) else 0)
            if not qty:
                continue
            amount = order["value"] - (old[i]["value"] if i < len(old) else 0)
            key = order["id"]
            trade_date = datetime.fromisoformat(ev["at"]).astimezone(oms_core.IST).date()
            fills.append(dict(id=f"{rev}-{key}", order_id=key, revision=rev,
                              trade_date=trade_date.isoformat(), symbol=order["symbol"],
                              side=order["side"], qty=qty, price=amount // qty,
                              amount=amount, realized=realized[key]))
    view = oms_core.view(state)
    if entries != [{k:v for k,v in p.items() if k != "account"} for p in postings]:
        errors.append("Stored postings differ from the replayed paper journal.")
    if state != row["snapshot"]:
        errors.append("Paper holdings, cash or orders differ from the replayed account.")
    errors.extend(view["integrity"]["errors"])
    audit = dict(decisions=len(events), postings=len(postings), errors=errors, ok=not errors)
    return dict(fills=fills, initial=state["initial"], view=view, audit=audit, revision=row["revision"])


def _deliver(position, fill):
    """Recompute basis independently. Split and bonus lots retain total cost."""
    qty, amount = fill["qty"], fill["amount"]
    if fill["side"] == "BUY":
        position["settled_qty"] += qty
        position["settled_cost"] += amount
        return -amount, 0
    held = position["settled_qty"] + position["extra_qty"]
    if held < qty:
        raise ValueError("Sale exceeds the shares delivered in the settlement book.")
    basis = (position["settled_cost"] * qty + held // 2) // held
    if qty < held:
        # A simulated split can reduce average basis below one paise. Keep
        # the last paise with the open position until the last share leaves.
        basis = min(basis, max(0, position["settled_cost"] - 1))
    position["settled_qty"] -= qty
    position["settled_cost"] -= basis
    return amount, amount - basis


def _template(cash, positions):
    rows = ["symbol,qty,amount_inr", f"CASH,0,{cash//100}.{cash%100:02}"]
    for p in positions:
        if p["delivered_qty"]:
            amount = p["settled_cost"]
            rows.append(f"{p['symbol']},{p['delivered_qty']},{amount//100}.{amount%100:02}")
    return "\n".join(rows) + "\n"


def report(paper, source, today, events, as_of=None):
    """Mark known fills as due without silently delivering any of them."""
    view, initial = paper["view"], paper["initial"]
    errors = paper["audit"]["errors"].copy()
    minimum = max(view["summary"]["day"], events[-1]["as_of"] if events else "1900-01-01")
    day = max(today, minimum) if as_of is None else iso(as_of)
    if day < minimum:
        raise ValueError(f"Choose {minimum} or later. Earlier balances are in the audit snapshots.")
    if date.fromisoformat(day) > max(date.fromisoformat(minimum), date.fromisoformat(today) + timedelta(days=366)):
        raise ValueError("Project at most one year ahead.")
    fills = {f["id"]:f.copy() for f in paper["fills"]}
    book = {sym:dict(symbol=sym, qty=0, cost=0, unrealized=0, settled_qty=0, settled_cost=0,
                     extra_qty=0, delivered_qty=0) for sym in sorted({f["symbol"] for f in fills.values()})}
    for p in view["positions"]:
        book[p["symbol"]].update(qty=p["qty"], cost=p["cost"], unrealized=p["unrealized"])
    holidays, settled_cash, settled_realized, dividends = [], initial, 0, 0
    adjustments, statement_status = 0, "UNCHECKED"
    for event in events:
        kind = event["kind"]
        if kind == "STATEMENT":
            statement_status = "MISMATCH" if event["mismatches"] else "MATCHED"
        elif kind in ("SETTLE","DIVIDEND","BONUS","SPLIT","ADJUST") and statement_status != "UNCHECKED":
            statement_status = "STALE"
        if kind == "CALENDAR":
            holidays = event["holidays"]
        elif kind == "SETTLE":
            for item in event["batch"]:
                f = fills.get(item["id"])
                if (not f or f.get("settled_on") or f["revision"] > event["revision"]
                        or item["due_date"] > event["as_of"]):
                    errors.append("A settled obligation differs from paper history.")
                    continue
                if any(name in item and f[name] != item[name]
                       for name in ("trade_date", "symbol", "side", "qty", "amount")):
                    errors.append(f"Settled fill {f['id']} differs from its frozen execution.")
                f.update(due_date=item["due_date"], settled_on=event["as_of"])
                delta, gain = _deliver(book[f["symbol"]], f)
                settled_cash += delta
                settled_realized += gain
        elif kind == "DIVIDEND":
            dividends += event["cash_delta"]
            settled_cash += event["cash_delta"]
        elif kind == "ADJUST":
            adjustments += event["cash_delta"]
            settled_cash += event["cash_delta"]
        elif kind in ("SPLIT", "BONUS"):
            book[event["symbol"]]["extra_qty"] += event["share_delta"]
    statuses, outstanding, unsettled = Counter(), Counter(), set()
    payable = receivable = 0
    for f in fills.values():
        f.setdefault("settled_on", None)
        if f["settled_on"]:
            f["status"] = "SETTLED"
        else:
            unsettled.add(f["symbol"])
            f["due_date"] = due(f["trade_date"], holidays)
            f["status"] = "DUE" if f["due_date"] <= day else "PENDING"
            if f["side"] == "BUY":
                payable += f["amount"]
                outstanding[f["symbol"]] += f["qty"]
            else:
                receivable += f["amount"]
                outstanding[f["symbol"]] -= f["qty"]
        statuses[f["status"]] += 1
    s = view["summary"]
    if settled_cash + receivable - payable != s["cash"] + dividends + adjustments:
        errors.append("Settled cash and open obligations differ from paper cash plus dividends and adjustments.")
    if settled_cash + sum(p["settled_cost"] for p in book.values()) != initial + dividends + adjustments + settled_realized:
        errors.append("Settlement cost basis and realized profits do not balance.")
    if sum(f["realized"] for f in fills.values()) != s["realized"]:
        errors.append("Realized paper P&L differs from executions.")
    for p in book.values():
        p["delivered_qty"] = p["settled_qty"] + p["extra_qty"]
        if p["qty"] != p["settled_qty"] + outstanding[p["symbol"]]:
            errors.append(f"{p['symbol']} delivered shares plus pending shares differ from paper holdings.")
        if not p["extra_qty"] and p["symbol"] not in unsettled:
            if p["cost"] != p["settled_cost"]:
                errors.append(f"{p['symbol']} settled cost differs from paper cost.")
    summary = dict(initial=initial, cash=s["cash"], settled_cash=settled_cash, payable=payable,
                   receivable=receivable, due=statuses["DUE"], pending=statuses["PENDING"],
                   settled=statuses["SETTLED"], realized=s["realized"], unrealized=s["unrealized"],
                   equity=s["equity"], dividends=dividends, adjustments=adjustments, settled_realized=settled_realized)
    return dict(source=source, revision=paper["revision"], version=len(events), today=today,
                as_of=day, min_as_of=minimum, holidays=holidays, summary=summary,
                working_day=business(day, holidays), positions=list(book.values()),
                fills=list(reversed(fills.values())), events=list(reversed(events)),
                statement_template=_template(settled_cash, book.values()), statement=None,
                statement_status=statement_status,
                audit=dict(paper["audit"], errors=errors, ok=not errors))


def change(r, op, params):
    """Create one append-only record and, for a statement, a transient comparison."""
    day, summary = r["as_of"], r["summary"]
    event = dict(version=r["version"]+1, revision=r["revision"], as_of=day, kind=op.upper())
    statement = None
    if not r["audit"]["ok"] and op != "audit":
        raise ValueError("Paper ledger discrepancy. Review the audit before making changes.")
    if op == "calendar":
        holidays = sorted(set(iso(h) for h in params["holidays"]))
        if any(e["as_of"] in holidays and e["kind"] in ("SETTLE","DIVIDEND","SPLIT","BONUS")
               for e in r["events"]):
            raise ValueError("A non-trading day cannot invalidate a recorded settlement or entitlement.")
        event.update(holidays=holidays, message=f"Replaced calendar with {len(holidays)} non-trading dates.")
    elif op == "settle":
        if not r["working_day"]:
            raise ValueError("Select a weekday outside the non-trading calendar.")
        due_now = [f for f in reversed(r["fills"]) if f["status"] == "DUE"]
        batch = [{name:f[name] for name in ("id","trade_date","due_date","symbol","side","qty","amount")}
                 for f in due_now]
        if not batch:
            raise ValueError("No fills are due for settlement.")
        cash_delta = sum(f["amount"] if f["side"] == "SELL" else -f["amount"] for f in due_now)
        if cash_delta + summary["settled_cash"] < 0:
            raise ValueError("Insufficient delivery cash. Review earlier adjustments before settling.")
        label = "fill" if len(batch) == 1 else "fills"
        event.update(batch=batch, cash_delta=cash_delta, message=f"Settled {len(batch)} due {label}.")
    elif op == "adjust":
        amount, reason = params["amount"], params["reason"].strip()
        if type(amount) is not int or not 0 < abs(amount) <= 100_000_000:
            raise ValueError("Choose a nonzero signed correction up to INR 1,000,000.")
        if not 5 <= len(reason) <= 160 or not reason.isprintable():
            raise ValueError("Describe the reason in 5 to 160 printable characters.")
        if amount < 0:
            # Check each known settlement date separately. A later sale may
            # not be used to finance an earlier purchase.
            cash = summary["settled_cash"] + amount
            flows = Counter()
            for f in r["fills"]:
                if f["status"] != "SETTLED":
                    flows[f["due_date"]] += f["amount"] if f["side"] == "SELL" else -f["amount"]
            shortage = cash < 0
            for when in sorted(flows):
                cash += flows[when]
                shortage |= cash < 0
            if shortage:
                raise ValueError("The correction would overdraw settled cash or outstanding obligations.")
        event.update(reason=reason, cash_delta=amount, message=f"Cash correction {amount:+d} paise. {reason}")
    elif op == "entitlement":
        # Internal only. The servicing store holds the account lock and has
        # verified the signatories. Never derive eligibility from today's lot.
        from edgedesk.settlement import entitlements
        terms = params["terms"]
        evidence = entitlements.evaluate(r, terms, frozen=params["frozen"])
        if evidence["status"] != "eligible":
            raise ValueError(evidence["reason"])
        if not r["working_day"] or day != r["today"] or day < terms["payment_date"]:
            raise ValueError("An approved paper payment requires a due working day.")
        sym, kind = terms["symbol"], terms["kind"]
        if any(e.get("reference") == terms["reference"] or (
                e["kind"] == kind and e.get("symbol") == sym and
                (e.get("record_date") == terms["record_date"] or
                 (not e.get("reference") and e["as_of"] in (day, terms["payment_date"]))))
                for e in r["events"]):
            raise ValueError("A matching benefit already exists in the settlement book.")
        event.update(kind=kind, symbol=sym, eligible_qty=evidence["held"],
                     reference=terms["reference"], record_date=terms["record_date"],
                     payment_date=terms["payment_date"],
                     message=f"{sym} {kind.lower()} for {evidence['held']} record-date shares.")
        if kind == "DIVIDEND":
            event.update(amount=terms["amount"], cash_delta=evidence["cash_delta"])
        else:
            held = next(p["delivered_qty"] for p in r["positions"] if p["symbol"] == sym)
            if held + evidence["share_delta"] > 100_000_000:
                raise ValueError("The resulting delivered quantity exceeds the paper limit.")
            event.update(numerator=terms["numerator"], denominator=terms["denominator"],
                         share_delta=evidence["share_delta"])
    elif op == "action":
        sym, kind = params["symbol"], params["kind"]
        if not r["working_day"]:
            raise ValueError("Choose a working date for the entitlement.")
        if any(e["kind"] == kind and e.get("symbol") == sym and e["as_of"] == day for e in r["events"]):
            raise ValueError("This entitlement was already recorded for that symbol and date.")
        held = next((p["delivered_qty"] for p in r["positions"] if p["symbol"] == sym), 0)
        if not held or any(f["symbol"] == sym and f["status"] != "SETTLED" for f in r["fills"]):
            raise ValueError("Choose a delivered holding with no pending or due fills.")
        event.update(symbol=sym, kind=kind, eligible_qty=held)
        if kind == "DIVIDEND":
            rate = params.get("amount")
            if not rate or "numerator" in params or "denominator" in params or held * rate > 10**12:
                raise ValueError("Use a positive dividend in paise per share, within the simulation limit.")
            event.update(cash_delta=held*rate, amount=rate, message=f"{sym} dividend on {held} shares at {rate} paise.")
        elif kind in ("SPLIT", "BONUS"):
            num, den = params.get("numerator"), params.get("denominator")
            if not num or not den or "amount" in params or (kind == "SPLIT" and num <= den):
                raise ValueError("Enter a positive ratio. Splits must increase share count.")
            units, residue = divmod(held * num, den)
            extra = units - held if kind == "SPLIT" else units
            if residue or extra + held > 10**8:
                raise ValueError("Use whole-share entitlements up to 100 million shares.")
            event.update(share_delta=extra, numerator=num, denominator=den,
                         message=f"{sym} {kind.lower()} {num}:{den} added {extra} shares.")
        else:
            raise ValueError("Unknown corporate action.")
    elif op == "statement":
        account = dict(summary=dict(cash=summary["settled_cash"]),
                       positions=[dict(symbol=p["symbol"], qty=p["delivered_qty"], cost=p["settled_cost"])
                                  for p in r["positions"] if p["delivered_qty"]])
        statement = statement_check.compare(account, params["csv_text"])
        count = len(statement["differences"])
        rows = "row" if statement["checked"] == 1 else "rows"
        issues = "discrepancy" if count == 1 else "discrepancies"
        event.update(checked=statement["checked"], mismatches=count,
                     message=f"Checked {statement['checked']} {rows} and found {count} {issues}.")
    elif op == "audit":
        event.update(message="Books reconciled." if r["audit"]["ok"] else "Audit found discrepancies.")
    else:
        raise ValueError("Unknown settlement command.")
    return event, statement


def example():
    """Fictional settled opening lot, sale due today and a newer pending purchase."""
    start = dict(action="open", cash=10_000_000, quotes={"RELIANCE":152000,"INFY":171000})
    at = "2025-02-13T11:00:00+05:30"
    state = paper_seed.initialize(start, at)
    journal = [dict(entry, revision=0) for entry in state["journal"]]
    events = [dict(command=start, revision=0, at=at)]
    history = []
    for rev, (day, symbol, side, qty) in enumerate([
            ("13","RELIANCE","BUY",10), ("14","RELIANCE","SELL",3), ("17","INFY","BUY",5)], 1):
        stamp = f"2025-02-{day}T11:00:00+05:30"
        if rev == 2:
            tick = dict(action="tick", symbol=symbol, price=153200, volume=30)
            events.append(dict(command=tick, revision=len(events), at=stamp, accepted=True,
                               receipt=oms_core.apply(state, tick, stamp)))
        cmd = dict(action="order", symbol=symbol, side=side, qty=qty, kind="MARKET")
        n, index = len(state["journal"]), len(events)
        events.append(dict(command=cmd, revision=index, at=stamp, accepted=True,
                           receipt=oms_core.apply(state, cmd, stamp)))
        journal.extend(dict(entry, revision=index) for entry in state["journal"][n:])
        if rev == 1:
            opening = replay(dict(revision=index, snapshot=state), events, journal, oms_core.apply)
            first = report(opening, "demo", "2025-02-14", [])
            event, _ = change(first, "settle", {})
            history.append(event)
            snapshot = report(opening, "demo", "2025-02-14", history)
            event.update(at="2025-02-14T09:00:00+05:30", snapshot=snapshot["summary"],
                         audit=snapshot["audit"], statement_status=snapshot["statement_status"])
    paper = replay(dict(revision=4, snapshot=state), events, journal, oms_core.apply)
    return report(paper, "demo", "2025-02-17", history)
