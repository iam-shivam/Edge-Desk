"""Isolated, long-only paper margin book. Money in paise and rates in basis points."""
from copy import deepcopy
from datetime import datetime

from edgedesk.risk import liquidation, portfolio_margin
from edgedesk.risk.portfolio_margin import charge
from edgedesk.trading import oms_core
from edgedesk.trading.fix_broker import MARKS

# Fictional inventory is separate from trading positions. Pledge never creates cash.
INVENTORY = {"GILT": (100, 10000, 1000), "ETF": (200, 8000, 2500)}
DEFAULT = dict(initial=2500, maintenance=2000, warning=8000, grace=5,
               concentration=500, threshold=5_000_000, liquidity=150)
STALE_SECONDS = 900
CAP = 1_500_000
MAX_BALANCE = 1_000_000_000_000


# Activation is always per simulated owner. Existing journals stay on classic margin.
CONTROLS = dict(portfolio=False, automatic=False, correlation=3500, cap_bp=6000,
                clip=100, cost_bp=0)


def asset_cap(state):
    controls = state["controls"]
    return CAP * controls["cap_bp"] // 10000 if controls["portfolio"] else CAP


def day(at):
    return datetime.fromtimestamp(at, oms_core.IST).date().isoformat()


def new(at):
    return dict(opened=at, capital=1_000_000, realized=0, positions={}, orders={},
                controls=dict(CONTROLS), next_slice=None,
                totals=dict(sales=0, shares=0, cancelled=0, cost=0),
                next_order=1, policy=dict(DEFAULT), call=None, calls=0, status="HEALTHY",
                day=day(at), opening_pnl=0, offset=0, source=None,
                marks={**MARKS, **{s: row[1] for s, row in INVENTORY.items()}},
                stamps={s: at for s in (*MARKS, *INVENTORY)},
                collateral={s: dict(pledged=0, haircut=row[2]) for s, row in INVENTORY.items()})


def collateral(state, symbol, shock=0, extra=0):
    asset = state["collateral"][symbol]
    mark = state["marks"][symbol] * (10000 + shock) // 10000
    gross = mark * asset["pledged"]
    rate = min(10000, asset["haircut"] + extra)
    net = gross * (10000 - rate) // 10000
    limit = asset_cap(state)
    return dict(symbol=symbol, units=INVENTORY[symbol][0], pledged=asset["pledged"],
                free=INVENTORY[symbol][0]-asset["pledged"], haircut=rate, mark=mark,
                gross=gross, deduction=gross-net, capped=max(0, net-limit), eligible=min(limit, net))


def mark_to_market(state, shock=0, volatility=0, extra_haircut=0):
    """Conservative asset rounding and upward margin rounding. A shared shock is correlated."""
    policy = state["policy"]
    pledges = [collateral(state, k, shock, extra_haircut) for k in INVENTORY]
    eligible = sum(p["eligible"] for p in pledges)
    rows = []
    for symbol in MARKS:
        pos = state["positions"].get(symbol, {"qty":0, "cost":0})
        mark = max(1, state["marks"][symbol] * (10000 + shock) // 10000)
        market = pos["qty"] * mark
        working = sum(o["remaining"] for o in state["orders"].values() if o["symbol"] == symbol)
        gross = market + working * mark
        # The submitted quantity is reserved at the current simulated mark until filled or cancelled.
        premium = volatility + (policy["liquidity"] if symbol == "TCS" else 0)
        def required(value, rate):
            surcharge = charge(max(0, value-policy["threshold"]), policy["concentration"])
            return charge(value, min(10000, rate+premium)) + surcharge
        initial = required(gross, policy["initial"])
        reserved = initial-required(market, policy["initial"])
        rows.append(dict(symbol=symbol, qty=pos["qty"], cost=pos["cost"], working=working,
                         price=mark, market=market, exposure=gross, initial=initial, reserved=reserved,
                         maintenance=required(market, policy["maintenance"])+reserved,
                         unrealized=market-pos["cost"], liquidity_bp=premium,
                         concentration=charge(max(0, gross-policy["threshold"]), policy["concentration"])))
    result = {k:sum(row[k] for row in rows) for k in
              ("exposure", "market", "initial", "maintenance", "reserved", "unrealized", "concentration")}
    analysis = portfolio_margin.compare(rows, policy, state["controls"], volatility, pledges, CAP)
    result["portfolio"] = analysis
    if state["controls"]["portfolio"]:
        result.update(initial=analysis["initial"], maintenance=analysis["maintenance"])
    pnl = state["realized"] + result["unrealized"]
    cash_equity = state["capital"] + pnl
    equity = cash_equity + eligible
    free = equity - result["initial"]
    usage = (result["initial"] * 10000 + equity - 1) // equity if equity > 0 else None
    return dict(**result, positions=rows, collateral=pledges, eligible=eligible, pnl=pnl,
                realized=state["realized"], capital=state["capital"], cash_equity=cash_equity,
                equity=equity, available=free, usage=usage,
                shortfall=max(0, result["maintenance"]-equity), restore=max(0, -free))


def stale(state, now):
    needed = set(state["positions"]) | {o["symbol"] for o in state["orders"].values()}
    needed.update(k for k, a in state["collateral"].items() if a["pledged"])
    return sorted(k for k in needed if now-state["stamps"][k] >= STALE_SECONDS)


def condition(state, metrics, now):
    call = state["call"]
    if metrics["shortfall"] or (call and metrics["restore"]):
        return "RESTRICTED" if call and now >= call["deadline"] else "MARGIN_CALL"
    if call:
        return "RECOVERED"
    if metrics["usage"] is None or metrics["usage"] >= state["policy"]["warning"]:
        return "WARNING"
    return "HEALTHY"


def report(state, at):
    now = at + state["offset"]
    m = mark_to_market(state)
    m["day_pnl"] = m["pnl"] - state["opening_pnl"] if day(now) == state["day"] else 0
    status = condition(state, m, now)
    if state["status"] == "RECOVERED" and not m["restore"]:
        status = "RECOVERED"
    return dict(**m, mode="paper", status=status, now=now, policy=state["policy"],
                call=state["call"], calls=state["calls"], stale=stale(state, now),
                stale_after=STALE_SECONDS, source=state["source"], stamps=state["stamps"],
                orders=list(state["orders"].values()), cap=asset_cap(state),
                controls=dict(state["controls"]), recovery=recovery(state, now, m),
                buying_power=max(0, m["available"]) * 10000 // state["policy"]["initial"]
                if not state["call"] and not stale(state, now) else 0)


def project_sale(state, symbol, qty, cost):
    # Closing at the mark realizes existing P&L. Only execution cost reduces equity.
    positions = dict(state["positions"])
    pos = positions[symbol]
    value = qty * state["marks"][symbol]
    positions[symbol] = dict(qty=pos["qty"]-qty, cost=pos["cost"])
    simulated = dict(state, positions=positions, realized=state["realized"]+value-cost)
    return mark_to_market(simulated)


def next_action(state, metrics):
    def project(symbol, qty, cost):
        return project_sale(state, symbol, qty, cost)
    return liquidation.choose(state, metrics, project)


def recovery(state, now, metrics):
    call = state["call"]
    automatic = state["controls"]["automatic"]
    plan = None
    due = None
    if not call:
        phase = "ARMED" if automatic else "OFF"
    elif not state["positions"] and not state["orders"]:
        phase = "DEFAULTED" if now >= call["deadline"] else "FUNDING_REQUIRED"
    elif stale(state, now):
        phase = "STALE"
    else:
        plan = next_action(state, metrics)
        if not automatic:
            phase = "MANUAL"
        else:
            due = state["next_slice"] or call["deadline"]
            phase = "GRACE" if now < call["deadline"] else "WAITING" if now < due else "DUE"
    return dict(phase=phase, due=due, plan=plan, totals=dict(state["totals"]),
                interval=liquidation.INTERVAL)


def liquidate(state, now, before):
    """Internal worker step. Always recompute after the database lock is acquired."""
    require(state["call"] and state["controls"]["automatic"] and state["next_slice"] is not None
            and now >= state["next_slice"] and now >= state["call"]["deadline"],
            "No paper liquidation is due.")
    if stale(state, now):
        return "Paused automatic recovery for stale prices", dict(kind="pause")
    plan = next_action(state, before)
    require(plan, "No exposure remains to reduce.")
    totals = state["totals"]
    if plan["kind"] == "cancel":
        change(state, dict(action="cancel", order=plan["order"]), now)
        totals["cancelled"] += 1
        return f"Auto-cancelled order {plan['order']} · {plan['symbol']}", plan
    change(state, dict(action="close", symbol=plan["symbol"], qty=plan["qty"]), now)
    state["realized"] -= plan["cost"]
    totals["sales"] += 1
    totals["shares"] += plan["qty"]
    totals["cost"] += plan["cost"]
    return f"Auto-closed {plan['qty']} {plan['symbol']}", plan


def stress(state, shock, volatility, haircut):
    m = mark_to_market(state, shock, volatility, haircut)
    return dict(shock=shock, volatility=volatility, haircut=haircut, equity=m["equity"],
                initial=m["initial"], maintenance=m["maintenance"], available=m["available"],
                shortfall=m["shortfall"], change=m["equity"]-mark_to_market(state)["equity"])


def require(ok, message):
    if not ok:
        raise ValueError(message)


def change(state, cmd, now):
    action, symbol = cmd["action"], cmd.get("symbol")
    qty = cmd.get("qty", 0)
    orders = state["orders"]
    assets = state["collateral"]
    positions = state["positions"]
    price = state["marks"].get(symbol)
    if action in ("reserve", "fill", "release"):
        require(not state["call"], "Resolve the open margin call first.")
        require(not stale(state, now), "Refresh stale marks before adding risk or releasing collateral.")
    if action == "reserve":
        require(len(orders) < 100, "Cancel or fill a working order first.")
        require(now - state["stamps"][symbol] < STALE_SECONDS, "Refresh this simulated price first.")
        number = state["next_order"]
        state["next_order"] += 1
        orders[str(number)] = dict(id=number, symbol=symbol, remaining=qty)
        return f"Reserved {qty} {symbol} · order {number}"
    if action in ("fill", "cancel"):
        key = str(cmd["order"])
        require(key in orders, "No remaining quantity on this order.")
        order = orders[key]
        symbol = order["symbol"]
        if action == "cancel":
            del orders[key]
            return f"Released order {key}"
        require(0 < qty <= order["remaining"], "Fill exceeds the remaining shares.")
        order["remaining"] -= qty
        if not order["remaining"]:
            del orders[key]
        pos = positions.setdefault(symbol, dict(qty=0, cost=0))
        pos["qty"] += qty
        pos["cost"] += qty * state["marks"][symbol]
        return f"Filled {qty} {symbol} · order {key}"
    if action == "close":
        pos = positions.get(symbol)
        require(pos and 0 < qty <= pos["qty"], "Choose an available long position.")
        require(now-state["stamps"][symbol] < STALE_SECONDS, "Refresh the mark before closing.")
        cost = oms_core._allocate(pos["cost"], qty, pos["qty"])
        state["realized"] += qty*price-cost
        pos["cost"] -= cost
        pos["qty"] -= qty
        if not pos["qty"]:
            del positions[symbol]
        return f"Closed {qty} {symbol}"
    if action in ("pledge", "release", "haircut"):
        a = assets[symbol]
        if action == "haircut":
            a["haircut"] = cmd["bp"]
            return f"Changed {symbol} haircut"
        require(now-state["stamps"][symbol] < STALE_SECONDS, "Refresh this collateral mark first.")
        units = a["pledged"] + (qty if action == "pledge" else -qty)
        require(0 <= units <= INVENTORY[symbol][0], "Insufficient free or pledged collateral units.")
        a["pledged"] = units
        return f"{'Pledged' if action=='pledge' else 'Released'} {qty} {symbol}"
    if action == "mark":
        state["marks"][symbol] = cmd["price"]
        state["stamps"][symbol] = now
        return f"Repriced {symbol}"
    if action == "refresh":
        state["stamps"] = dict.fromkeys(state["marks"], now)
        return "Confirmed all simulated marks"
    if action == "fund":
        state["capital"] += cmd["amount"]
        require(state["capital"] <= MAX_BALANCE, "Simulation capital limit reached.")
        return "Added virtual cash"
    if action == "controls":
        state["controls"] = dict(cmd["controls"])
        mode = "Portfolio" if state["controls"]["portfolio"] else "Classic"
        enabled = "on" if state["controls"]["automatic"] else "off"
        return f"{mode} margin · automatic liquidation {enabled}"
    if action == "policy":
        p = cmd["policy"]
        require(p["initial"] > p["maintenance"], "Initial margin must exceed maintenance.")
        require(p["initial"] + p["liquidity"] + p["concentration"] <= 10000,
                "Combined rates cannot exceed 100%.")
        state["policy"] = dict(p)
        return "Updated margin policy"
    if action == "advance":
        state["offset"] += cmd["minutes"] * 60
        return f"Advanced simulation by {cmd['minutes']} minutes"
    if action == "import":
        require(not positions and not orders and not state["source"] and not state["realized"],
                "Use a new margin book to import FIX positions.")
        snap = cmd["snapshot"]
        require(snap["positions"], "Fill a simulated FIX order first.")
        state["positions"] = deepcopy(snap["positions"])
        state["marks"].update(snap["marks"])
        state["stamps"].update(dict.fromkeys(snap["marks"], now))
        state["source"] = dict(epoch=snap["epoch"], revision=snap["revision"])
        return "Copied FIX positions and marks"
    raise ValueError("Unknown margin action.")


def apply(current, cmd, at):
    """Pure preview and commit path. Invalid instructions leave the original state untouched."""
    action = cmd["action"]
    s = new(at) if action == "reset" else deepcopy(current)
    before = mark_to_market(s)
    now = at + s["offset"]
    if s["day"] != day(now):
        s.update(day=day(now), opening_pnl=before["pnl"])
    details = {}
    if action == "liquidate":
        message, decision = liquidate(s, now, before)
        details["liquidation"] = decision
    elif action == "reset":
        message = "Opened fresh simulation"
    elif action == "deadline":
        message = "Call deadline reached"
    else:
        message = change(s, cmd, now)
    now = at + s["offset"]
    after = mark_to_market(s)
    if action in ("reserve", "fill", "release"):
        require(after["available"] >= 0, "Insufficient initial margin after this change.")
    if action == "reserve":
        require(after["exposure"] <= MAX_BALANCE and
                sum(r["qty"]+r["working"] for r in after["positions"]) <= 5_000_000,
                "Simulation exposure limit reached.")
    status = condition(s, after, now)
    if status == "MARGIN_CALL" and not s["call"]:
        s["calls"] += 1
        s["call"] = dict(id=s["calls"], opened=now, deadline=now+s["policy"]["grace"]*60,
                         shortfall=after["shortfall"])
    elif status == "RECOVERED":
        s["call"] = None
    if (status == "RESTRICTED" and s["controls"]["automatic"]
            and (s["positions"] or s["orders"]) and not stale(s, now)):
        s["next_slice"] = now+liquidation.INTERVAL if action == "liquidate" else s["next_slice"] or now
    else:
        s["next_slice"] = None
    s["status"] = status
    transition = status if status != current["status"] else None
    return s, dict(message=message, action=action, at=now, status=status, transition=transition,
                   equity=after["equity"], available=after["available"], initial=after["initial"],
                   usage=after["usage"], eligible=after["eligible"], shortfall=after["shortfall"],
                   call_id=(s["call"] or current["call"] or {}).get("id"),
                   reserved_change=after["reserved"]-before["reserved"],
                   collateral_change=after["eligible"]-before["eligible"], **details)


def sample_book(commands, caption):
    at = 1800000000
    state, history = new(at), []
    for revision, command in enumerate(commands, 1):
        at += 1
        state, entry = apply(state, command, at)
        history.insert(0, dict(revision=revision, **entry))
    return dict(**report(state, at), revision=len(history), history=history, caption=caption,
                scenario=stress(state, -1000, 300, 500))


def examples():
    risk = [dict(action="controls", controls=dict(CONTROLS, portfolio=True))]
    for order, (symbol, qty) in enumerate((("INFY", 100), ("RELIANCE", 80), ("TCS", 50)), 1):
        risk.extend((dict(action="reserve", symbol=symbol, qty=qty), dict(action="fill", order=order, qty=qty)))
    sale = [dict(action="controls", controls=dict(CONTROLS, automatic=True)),
            dict(action="reserve", symbol="INFY", qty=350), dict(action="fill", order=1, qty=350),
            dict(action="mark", symbol="INFY", price=8000), dict(action="advance", minutes=5),
            dict(action="liquidate"), dict(action="fund", amount=100000)]
    return dict(risk=sample_book(risk, "Three equal holdings · Compare classic margin with the fictional portfolio model."),
                sale=sample_book(sale, "Frozen example · A ₹1,000 deposit after the first 100 shares reduces the next sale to 50 shares."))


def example():
    at = 1800000000
    state, history = new(at), []
    for cmd in (dict(action="reserve", symbol="INFY", qty=350), dict(action="fill", order=1, qty=350),
                dict(action="mark", symbol="INFY", price=8000), dict(action="pledge", symbol="GILT", qty=50)):
        at += 60
        state, entry = apply(state, cmd, at)
        history.insert(0, dict(revision=len(history)+1, **entry))
    return dict(**report(state, at), revision=len(history), history=history, examples=examples(),
                scenario=stress(state, -1000, 300, 500))
