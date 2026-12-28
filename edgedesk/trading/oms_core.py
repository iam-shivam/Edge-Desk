"""Deterministic, long-only paper execution. All amounts are integer paise.

A caller supplies simulated quotes, the IST clock and a serialized transaction.
No broker, network, random source, commission or interest is involved.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

from edgedesk.trading.matching import OrderBook
from edgedesk.trading import routing, slicing

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_LIMITS = dict(max_order=2_500_000, max_symbol=5_000_000,
                      max_gross=10_000_000, daily_loss=300_000)
FREE, HELD, STOCK = "Available cash", "Reserved cash", "Inventory"
CAPITAL, PNL = "Capital", "Realized P&L"
PENDING = {"OPEN", "PARTIAL"}


def _positive(n, label, cap=10**12):
    if type(n) is not int or not 0 < n <= cap:
        raise ValueError(f"Expected a positive integer {label} up to {cap}.")
    return n


def _symbol(command):
    symbol = command.get("symbol")
    if not isinstance(symbol, str) or not 1 <= len(symbol) <= 30 or not all(
            c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789&.-" for c in symbol):
        raise ValueError("Invalid symbol.")
    return symbol


def _post(s, now, o, memo, debit, credit, amount):
    if amount <= 0 or debit == credit:
        raise ValueError("Invalid ledger entry.")
    s["journal"].append(dict(id=len(s["journal"]) + 1, at=now, order_id=o.get("id"),
                             symbol=o.get("symbol"), memo=memo, debit=debit,
                             credit=credit, amount=amount))


def _balances(s):
    balances = Counter()
    for item in s["journal"]:
        balances[item["debit"]] += item["amount"]
        balances[item["credit"]] -= item["amount"]
    return balances


def new_account(cash=10_000_000):
    """Create an unfunded inventory with one balanced opening entry."""
    _positive(cash, "opening balance")
    state = dict(initial=cash, orders=[], positions={}, quotes={}, journal=[],
                 limits=DEFAULT_LIMITS.copy(), day=None, day_start=cash,
                 halted=False, loss_locked=False)
    _post(state, None, {}, "Opening capital", FREE, CAPITAL, cash)
    return state


def _market_value(s):
    return sum(p["qty"] * s["quotes"][sym]["price"] for sym, p in s["positions"].items())


def _equity(s):
    bal = _balances(s)
    return bal[FREE] + bal[HELD] + _market_value(s)


def roll_day(state, now):
    """Anchor a new IST day to the previous marks, before applying today's tick."""
    ts = datetime.fromisoformat(now)
    if ts.tzinfo is None:
        raise ValueError("Timestamp needs a timezone.")
    day = ts.astimezone(IST).date().isoformat()
    if state["day"] and day < state["day"]:
        raise ValueError("Cannot move the account to an earlier day.")
    if day != state["day"]:
        state.update(day=day, day_start=_equity(state), loss_locked=False)


def _shares_held(s, symbol):
    return sum(o["qty"] - o["filled"] for o in s["orders"] if o["symbol"] == symbol
               and o["status"] in PENDING and o["side"] == "SELL")


def _buy_risk(s, symbol, required, order=None):
    """Check marks plus remaining commitments, replacing this order's reservation."""
    if s["loss_locked"]:
        return "Daily loss limit reached. Buying resumes on the next IST day."
    limits = s["limits"]
    own = order["reserved"] if order else 0
    spent = order["value"] if order else 0
    if spent + required > limits["max_order"]:
        return "Order value exceeds the per-order limit."
    bal = _balances(s)
    if required > bal[FREE] + own:
        return "Insufficient available cash."
    marked = s["positions"].get(symbol, {}).get("qty", 0) * s["quotes"][symbol]["price"]
    pending = sum(o["reserved"] for o in s["orders"] if o["symbol"] == symbol)
    if marked + pending - own + required > limits["max_symbol"]:
        return "Symbol exposure limit exceeded."
    if _market_value(s) + bal[HELD] - own + required > limits["max_gross"]:
        return "Gross exposure limit exceeded."
    return ""


def _cancel(s, o, now, reason):
    if o["reserved"]:
        _post(s, now, o, "Release reservation", FREE, HELD, o["reserved"])
    o.update(status="CANCELLED", reason=reason, updated=now, reserved=0)
    if o.get("venue") == "algo":
        o.update(mark=s["quotes"][o["symbol"]]["price"], paused=False, due=None)
    elif o.get("venue") == "route":
        o.update(mark=s["quotes"][o["symbol"]]["price"])
        o["legs"] = [dict(r, state="CANCELLED") if r["state"] == "PENDING" else r
                     for r in o["legs"]]


def _enforce(s, now):
    # This latch stays set after recovery or a limit edit until the next IST day.
    if s["day_start"] - _equity(s) >= s["limits"]["daily_loss"]:
        s["loss_locked"] = True
    # Preserve older orders when a limit is tightened.
    for o in reversed(s["orders"]):
        if o["status"] not in PENDING:
            continue
        if o["side"] == "BUY":
            reason = _buy_risk(s, o["symbol"], o["reserved"], o)
        else:
            remaining = o["qty"] - o["filled"]
            reason = ("Order value exceeds the per-order limit."
                      if o["value"] + remaining * o["basis"] > s["limits"]["max_order"] else "")
        if reason:
            _cancel(s, o, now, reason)


def _allocate(total, units, denominator):
    """Round to nearest paise, ties up. Final sale consumes all residual cost."""
    return (total * units + denominator // 2) // denominator


def _buy(s, o, now, qty, amount, *, ticket=None):
    symbol = o["symbol"]
    earmarked = qty * o["basis"]
    left = o["reserved"] - earmarked
    reason = _buy_risk(s, symbol, amount + left, o)
    if reason:
        _cancel(s, o, now, reason)
        return False
    entry = ticket or o
    if amount > earmarked:
        _post(s, now, entry, "Price gap", HELD, FREE, amount - earmarked)
    _post(s, now, entry, "Buy fill", STOCK, HELD, amount)
    if earmarked > amount:
        _post(s, now, entry, "Price improvement", FREE, HELD, earmarked - amount)
    o["reserved"] = left
    p = s["positions"].setdefault(symbol, dict(qty=0, cost=0))
    p["qty"] += qty
    p["cost"] += amount
    return True


def _sell(s, o, now, qty, amount, *, ticket=None):
    symbol = o["symbol"]
    if o["value"] + amount > s["limits"]["max_order"]:
        _cancel(s, o, now, "Fill would exceed the per-order limit.")
        return False
    p = s["positions"][symbol]
    basis = _allocate(p["cost"], qty, p["qty"])
    entry = ticket or o
    _post(s, now, entry, "Sell fill", FREE, STOCK, min(basis, amount))
    if amount > basis:
        _post(s, now, entry, "Realized gain", FREE, PNL, amount - basis)
    elif basis > amount:
        _post(s, now, entry, "Realized loss", PNL, STOCK, basis - amount)
    p["qty"] -= qty
    p["cost"] -= basis
    if not p["qty"]:
        del s["positions"][symbol]
    return True


def _match(s, symbol, now):
    """One simulated liquidity pool per quote. Eligible orders consume it FIFO."""
    quote = s["quotes"][symbol]
    price = quote["price"]
    for o in s["orders"]:
        if o["symbol"] != symbol or o["status"] not in PENDING or o.get("venue") in ("depth","algo","route"):
            continue
        buy = o["side"] == "BUY"
        if o["kind"] == "LIMIT" and (price > o["price"] if buy else price < o["price"]):
            continue
        if o["kind"] == "STOP" and not o["triggered"]:
            if (price < o["price"] if buy else price > o["price"]):
                continue
            o.update(triggered=True, updated=now)
        qty = min(quote["volume"], o["qty"] - o["filled"])
        if qty == 0:
            continue
        amount = qty * price
        if not (_buy if buy else _sell)(s, o, now, qty, amount):
            continue
        o["filled"] += qty
        o["value"] += amount
        quote["volume"] -= qty
        o.update(status="FILLED" if o["filled"] == o["qty"] else "PARTIAL", updated=now)


def _reserve(s, command, now):
    symbol = _symbol(command)
    if s["halted"]:
        raise ValueError("Paper trading is halted.")
    if symbol not in s["quotes"]:
        raise ValueError("No simulated quote for this symbol.")
    side, kind = command.get("side"), command.get("kind")
    if side not in ("BUY", "SELL") or kind not in ("MARKET", "LIMIT", "STOP"):
        raise ValueError("Invalid side or order type.")
    qty = _positive(command.get("qty"), "quantity", 1_000_000)
    price = command.get("price")
    if kind == "MARKET" and price is not None:
        raise ValueError("Market orders do not accept a price.")
    basis = (s["quotes"][symbol]["price"] if kind == "MARKET"
             else _positive(price, "limit or stop price", 100_000_000))
    value = qty * basis
    if value > s["limits"]["max_order"]:
        raise ValueError("Order value exceeds the per-order limit.")
    if side == "BUY":
        reason = _buy_risk(s, symbol, value)
        if reason:
            raise ValueError(reason)
    else:
        held = s["positions"].get(symbol, {}).get("qty", 0)
        if qty > held - _shares_held(s, symbol):
            raise ValueError("Insufficient available shares.")
    o = dict(id=len(s["orders"]) + 1, symbol=symbol, side=side, kind=kind, qty=qty,
             price=price, basis=basis, filled=0, value=0, status="OPEN", triggered=False,
             reserved=value if side == "BUY" else 0, reason="", at=now, updated=now)
    s["orders"].append(o)
    if side == "BUY":
        _post(s, now, o, "Reserve cash", HELD, FREE, value)
    return o


def resting(state, symbol):
    return [o for o in state["orders"] if o.get("venue") == "depth"
            and o["symbol"] == symbol and o["status"] in PENDING]


def _parent(s, cmd, venue="algo", closed=False):
    key = _positive(cmd.get("parent_id"), "parent ID")
    parent = s["orders"][key-1] if key <= len(s["orders"]) else None
    if not parent or parent.get("venue") != venue or (not closed and parent["status"] not in PENDING):
        raise ValueError("Choose an active parent order.")
    return parent


def _schedule(s, cmd, now):
    op = cmd["op"]
    if op == "start":
        slicing.validate(cmd)
        if len(slicing.active(s["orders"])) >= 12:
            raise ValueError("Close an existing schedule before opening another.")
        p = _reserve(s, cmd, now)
        if cmd["market"]["anchor"] != s["quotes"][p["symbol"]]["price"]:
            raise ValueError("Reference price changed.")
        p.update(venue="algo", paused=False, index=0, volume=0, timeline=[], mark=None,
                 mid2=slicing.midpoint2(cmd["market"]), due=slicing.next_due(now, cmd["interval"]),
                 **{k:cmd[k] for k in ("strategy","slots","interval","participation","clip",
                                       "seq","weights","profile")})
    else:
        p = _parent(s, cmd)
        if op == "pause" and not p["paused"]:
            p.update(paused=True, due=None, updated=now)
        elif op == "resume" and p["paused"]:
            p.update(paused=False, due=slicing.next_due(now, p["interval"]), updated=now, seq=cmd["seq"])
        elif op == "cancel":
            _cancel(s, p, now, cmd.get("reason", "Cancelled by user"))
        elif op == "wait":
            slicing.progress(p, cmd, now)
            if p["index"] == p["slots"]:
                _cancel(s, p, now, "Schedule ended with unfilled shares")
        else:
            raise ValueError("That action is unavailable for this parent.")
    return dict(action="algo", order_id=p["id"], message=f"Parent #{p['id']} · {op}")


def _route(s, cmd, now):
    op = cmd["op"]
    if op == "mode":
        symbol = _symbol(cmd)
        key = routing.stream(symbol, cmd["venue_id"])
        if symbol not in s["quotes"] or cmd["mode"] not in routing.MODES:
            raise ValueError("Invalid paper venue setting.")
        s["venue_modes"] = {**s.get("venue_modes", {}), key:cmd["mode"]}
        return dict(action="route", message=f"{symbol} venue {cmd['venue_id']} · {cmd['mode']}")
    if op == "start":
        if not cmd["decision"]["routed"] or cmd["kind"] != "LIMIT":
            raise ValueError("No live liquidity inside the limit. Review the three venues.")
        if sum(routing.needs_work(o) for o in s["orders"]) >= 12:
            raise ValueError("Too many pending routes.")
        p = _reserve(s, cmd, now)
        p.update(venue="route", policy=cmd["policy"], mid2=cmd["decision"]["mid2"],
                 decisions=[], legs=[], timeline=[], index=0, mark=None)
        routing.allocate(p, cmd["decision"], now)
    else:
        p = _parent(s, cmd, "route", closed=op=="confirm")
        if op == "retry" and len(p["decisions"]) == 1:
            routing.allocate(p, cmd["decision"], now)
        elif op == "finish":
            _cancel(s, p, now, "No further eligible liquidity")
        elif op in ("skip","confirm"):
            leg = routing.leg_for(p, cmd["slot"])
            if op == "skip" and leg["state"] == "PENDING":
                routing.change(p, leg["slot"], state="SKIPPED", reason=cmd["reason"])
            elif (op == "confirm" and leg["state"] == "UNCONFIRMED"
                  and cmd["execution_id"] == leg["execution_id"]):
                routing.change(p, leg["slot"], state="RECOVERED", confirmed=now)
            else:
                raise ValueError("The routing acknowledgement changed.")
            p.update(updated=now)
        else:
            raise ValueError("Unknown route update.")
    return dict(action="route", order_id=p["id"], message=f"Route #{p['id']} · {op}")


def _child(s, p, cmd, now):
    if (cmd["symbol"] != p["symbol"] or cmd["side"] != p["side"]
            or cmd.get("price") != p["price"] or cmd["kind"] != "LIMIT" or cmd["tif"] != "IOC"
            or cmd.get("replace_id") or not 0 < cmd["qty"] <= p["qty"] - p["filled"]):
        raise ValueError("Child conflicts with parent instructions.")
    o = dict(id=len(s["orders"])+1, symbol=p["symbol"], side=p["side"], kind="LIMIT",
             qty=cmd["qty"], price=p["price"], basis=p["price"], filled=0, value=0,
             status="OPEN", triggered=False, reserved=0, reason="", at=now, updated=now,
             parent_id=p["id"], slot=cmd["slot"])
    if p["venue"] == "route":
        routing.prepare(p, cmd, o, now)
    else:
        slicing.progress(p, cmd, now, o)
    s["orders"].append(o)
    return o


def _exchange(s, cmd, now):
    """Replay the server's external queue against the authoritative reservations."""
    symbol = _symbol(cmd)
    if s["halted"]:
        raise ValueError("Paper trading is halted.")
    if symbol not in s["quotes"] or cmd["market"]["anchor"] != s["quotes"][symbol]["price"]:
        raise ValueError("The reference mark changed. Refresh market depth.")
    incoming = None
    venue = cmd.get("venue_id")
    lane = routing.stream(symbol, venue) if venue else symbol
    parent = _parent(s, cmd, "route" if venue else "algo") if "parent_id" in cmd else None
    if venue and (not parent or cmd.get("flow") or cmd.get("replace_id") or
                  s.get("venue_modes", {}).get(lane) in ("STALE","OFFLINE")):
        raise ValueError("Unavailable route leg.")
    if cmd.get("replace_id") is not None:
        key = _positive(cmd["replace_id"], "original order ID")
        prior = next((o for o in resting(s, symbol) if o["id"] == key), None)
        if not prior or prior["side"] != cmd["side"] or prior["filled"] != cmd["expected_filled"]:
            raise ValueError("Original order changed. Check its fills before replacing it.")
        _cancel(s, prior, now, "Replaced by a new exchange order")
    book = OrderBook.restore(cmd["market"], resting(s, lane))
    if cmd.get("flow"):
        _, _, trades = book.submit(cmd["side"], cmd["qty"])
    else:
        if cmd["kind"] not in ("MARKET", "LIMIT"):
            raise ValueError("Choose a market or limit order.")
        incoming = _child(s, parent, cmd, now) if parent else _reserve(s, cmd, now)
        priority, left, trades = book.submit(cmd["side"], cmd["qty"], cmd.get("price"),
                                             cmd["tif"], incoming["id"])
        incoming.update(venue="depth", priority=priority, tif=cmd["tif"])
        if cmd.get("replace_id"):
            incoming["replaces"] = cmd["replace_id"]
    for trade in trades:
        if not trade["order_id"]:
            continue
        order = s["orders"][trade["order_id"]-1]
        qty = trade["qty"]
        amount = qty * trade["price"]
        buy = order["side"] == "BUY"
        realized = 0
        if not buy:
            pos = s["positions"][symbol]
            realized = amount - _allocate(pos["cost"], qty, pos["qty"])
        # The parent owns the single reservation. Each fill posts to its child.
        owner = parent or order
        if not (_buy if buy else _sell)(s, owner, now, qty, amount, ticket=order):
            # Nothing is published on a failed match, including all earlier
            # price levels or the cancellation leg of a replacement.
            raise ValueError(owner["reason"])
        for item in ([parent, order] if parent else [order]):
            item["filled"] += qty
            item["value"] += amount
            item.update(status="FILLED" if item["filled"] == item["qty"] else "PARTIAL",
                        updated=now)
        trade.update(realized=realized, side=order["side"])
    if incoming:
        if left and cmd["tif"] == "IOC":
            _cancel(s, incoming, now, "IOC remainder cancelled")
        if venue:
            routing.posted(parent, incoming, now, s.get("venue_modes", {}).get(lane) == "ACK_LOSS")
            if parent["status"] == "FILLED":
                parent["mark"] = book.anchor
        elif parent:
            if parent["status"] == "FILLED":
                parent.update(mark=book.anchor, due=None)
            elif parent["index"] == parent["slots"]:
                _cancel(s, parent, now, "Schedule ended with unfilled shares")
        message = (f"Exchange #{incoming['id']} · {incoming['filled']} of {incoming['qty']} filled"
                   + (f" · {incoming['reason']}" if incoming["reason"] else ""))
    else:
        message = f"Simulated liquidity matched resting {symbol} orders."
    # A fill away from the valuation mark can itself trigger the loss latch.
    _enforce(s, now)
    s["depth"] = {**s.get("depth", {}), lane:book.external()}
    return dict(action="exchange", order_id=incoming["id"] if incoming else None,
                message=message, trades=trades)


def _execute(s, cmd, now):
    action = cmd.get("action")
    roll_day(s, now)
    if action == "exchange":
        return _exchange(s, cmd, now)
    if action == "algo":
        return _schedule(s, cmd, now)
    if action == "route":
        return _route(s, cmd, now)
    if action == "order":
        o = _reserve(s, cmd, now)
        _match(s, o["symbol"], now)
        return dict(action=action, order_id=o["id"], message=(
            f"Order #{o['id']} · " + (o["reason"] or o["status"].lower())))
    if action == "cancel":
        key = _positive(cmd.get("order_id"), "order ID")
        if key > len(s["orders"]):
            raise ValueError("Unknown order.")
        o = s["orders"][key - 1]
        if o["status"] not in PENDING:
            raise ValueError("Only open or partially filled orders can be cancelled.")
        _cancel(s, o, now, "Cancelled by user")
        return dict(action=action, order_id=key, message=f"Order #{key} cancelled.")
    if action == "tick":
        symbol = _symbol(cmd)
        s["quotes"][symbol] = dict(price=_positive(cmd.get("price"), "tick price", 100_000_000),
                                   volume=_positive(cmd.get("volume"), "liquidity", 1_000_000), at=now)
        _enforce(s, now)
        if not s["halted"]:
            _match(s, symbol, now)
        message = f"Updated simulated quote for {symbol}."
    elif action == "halt":
        if type(cmd.get("enabled")) is not bool:
            raise ValueError("Expected a boolean halt flag.")
        s["halted"] = cmd["enabled"]
        if s["halted"]:
            for o in s["orders"]:
                if o["status"] in PENDING:
                    _cancel(s, o, now, "Trading halted")
        message = "Trading halted. Open orders cancelled." if s["halted"] else "Trading resumed."
    elif action == "limits":
        s["limits"] = {k: _positive(cmd.get(k), k, 10**9) for k in DEFAULT_LIMITS}
        _enforce(s, now)
        message = "Risk limits updated."
    else:
        raise ValueError("Unknown action.")
    return dict(action=action, message=message)


def _reconcile(s, bal):
    """Compare ledger balances against order executions and open liabilities."""
    errors = []
    accounts = {FREE, HELD, STOCK, CAPITAL, PNL}
    for idx, entry in enumerate(s["journal"], 1):
        if (entry["id"] != idx or entry["debit"] == entry["credit"]
                or entry["debit"] not in accounts or entry["credit"] not in accounts
                or type(entry["amount"]) is not int or entry["amount"] <= 0):
            errors.append("Invalid ledger entry.")
            break
    units, locked = Counter(), Counter()
    net_cash = s["initial"]
    reserved = 0
    parents, children = {}, {}
    for idx, order in enumerate(s["orders"], 1):
        pending, buy = order["status"] in PENDING, order["side"] == "BUY"
        remaining = order["qty"] - order["filled"]
        expected = remaining * order["basis"] if pending and buy else 0
        if (order["id"] != idx or not 0 <= remaining <= order["qty"]
                or order["reserved"] != expected):
            errors.append("Order reservation mismatch.")
        reserved += expected
        if pending and not buy:
            locked[order["symbol"]] += remaining
        if order.get("venue") in ("algo","route"):
            parents[idx] = order
            continue  # A parent summarizes its children and holds only the remainder.
        if "parent_id" in order:
            if pending or order["parent_id"] not in parents:
                errors.append("Invalid child order.")
            children.setdefault(order["parent_id"], []).append(order)
        sign = 1 if buy else -1
        units[order["symbol"]] += order["filled"] * sign
        net_cash -= order["value"] * sign
    for key, p in parents.items():
        legs = children.get(key, [])
        if (p["filled"] != sum(o["filled"] for o in legs)
                or p["value"] != sum(o["value"] for o in legs)
                or p["index"] != len(p["timeline"])
                or p["index"] > (len(p["legs"]) if p["venue"] == "route" else p["slots"])
                or [(o["id"],o["slot"]) for o in legs] !=
                [(r["order_id"],r["slot"]) for r in p["timeline"] if r["order_id"]]):
            errors.append("Parent execution totals differ from its children.")
        if p["venue"] == "route":
            actual = {o["id"]:(o["venue_id"],o["execution_id"],o["filled"],o["value"]) for o in legs}
            recorded = {l["order_id"]:(l["venue"],l["execution_id"],l["filled"],l["executed"])
                        for l in p["legs"] if l["order_id"]}
            pending = sum(l["qty"] for l in p["legs"] if l["state"] == "PENDING")
            if (actual != recorded or len({o["execution_id"] for o in legs}) != len(legs)
                    or pending+p["filled"] > p["qty"] or pending and p["status"] not in PENDING):
                errors.append("Venue allocation and paper orders differ.")
    for sym in set(units) | set(s["positions"]):
        qty = s["positions"].get(sym, {}).get("qty", 0)
        if units[sym] != qty or locked[sym] > qty:
            errors.append(f"{sym} share balance mismatch.")
    cost = sum(p["cost"] for p in s["positions"].values())
    if bal[CAPITAL] != -s["initial"] or bal[FREE] + bal[HELD] != net_cash or bal[FREE] < 0:
        errors.append("Cash balance mismatch.")
    if bal[HELD] != reserved:
        errors.append("Reserved cash mismatch.")
    if bal[STOCK] != cost or net_cash + cost != s["initial"] - bal[PNL]:
        errors.append("Inventory or realized P&L mismatch.")
    return dict(ok=not errors, errors=errors)


def apply(state, command, now):
    """Commit a single paper command in memory only after validation succeeds.

    Existing journal rows and previous quotes are immutable. The persistence
    layer owns transaction locking, durable commits and request idempotency.
    """
    staged = dict(state, journal=state["journal"].copy(), quotes=state["quotes"].copy(),
                  positions={k: v.copy() for k, v in state["positions"].items()},
                  orders=[o.copy() for o in state["orders"]])
    receipt = _execute(staged, command, now)
    integrity = _reconcile(staged, _balances(staged))
    if not integrity["ok"]:
        raise ValueError("Ledger reconciliation failed.")
    state.update(staged)
    return receipt


def view(state):
    """Produce a dashboard projection. Journal and orders are newest first."""
    s = state
    bal = _balances(s)
    positions = []
    for symbol, p in sorted(s["positions"].items()):
        price = s["quotes"][symbol]["price"]
        value = p["qty"] * price
        locked = _shares_held(s, symbol)
        positions.append(dict(p, symbol=symbol, reserved=locked, available=p["qty"] - locked,
                              avg_price=_allocate(p["cost"], 1, p["qty"]), price=price,
                              market_value=value, unrealized=value - p["cost"]))
    orders = []
    for o in reversed(s["orders"]):
        average = _allocate(o["value"], 1, o["filled"]) if o["filled"] else None
        orders.append(dict(o, avg_price=average, remaining=o["qty"] - o["filled"]))
    cost = sum(p["cost"] for p in positions)
    market = _market_value(s)
    cash = bal[FREE] + bal[HELD]
    equity = cash + market
    summary = dict(cash=cash, available=bal[FREE], reserved=bal[HELD], cost=cost,
                   market_value=market, equity=equity, realized=-bal[PNL],
                   unrealized=market - cost, day_pnl=equity - s["day_start"],
                   day_start=s["day_start"], day=s["day"], loss_locked=s["loss_locked"],
                   open_orders=sum(o["status"] in PENDING for o in orders))
    return dict(quotes={k: v.copy() for k, v in s["quotes"].items()}, summary=summary,
                positions=positions, orders=orders, journal=[i.copy() for i in reversed(s["journal"])],
                limits=s["limits"].copy(), halted=s["halted"], integrity=_reconcile(s, bal))
