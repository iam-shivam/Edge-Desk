"""Causal research strategies, execution stresses and a deterministic offline preview.

Simulation amounts are integer paise. A run is a pure function of the tape and plan.
Nothing here reads or writes the trading account.
"""
from functools import lru_cache

from edgedesk.backtesting.replay_engine import simulate, PENDING
from edgedesk.backtesting.replay_data import demo

VERSION = 1
DEFAULTS = dict(capital=10_000_000, fee_bps=2, slippage_bps=5, latency=0,
                participation_bps=100, loss_bps=200)
STRESS = dict(bar=20, gap_pct=-5, volume_pct=10, extra_slippage=30, extra_latency=2)
MODELS = {"manual":"Manual", "hold":"Buy and hold", "breakout":"Opening range", "trend":"3 / 9 trend"}


def order(after, side, qty):
    return dict(after=after, action="order", side=side, kind="MARKET", qty=qty)


def signals(model, bars, cursor, settings, qty):
    """One entry opportunity per rule. Exit only the quantity owned at the signal."""
    if model == "hold":
        return [order(1, "BUY", qty)]
    if model not in ("breakout", "trend"):
        raise ValueError("Choose an available replay strategy.")
    closes = []
    commands = []
    for i, bar in enumerate(bars[:min(cursor, len(bars)-1)], 1):
        closes.append(bar["close"])
        if model == "breakout":
            if i <= 6:
                continue
            high = max(row["high"] for row in bars[:6])
            low = min(row["low"] for row in bars[:6])
            enter = closes[-1] > high
            exit_now = 2 * closes[-1] < high + low
        else:
            if i < 9:
                continue
            spread = 3 * sum(closes[-3:]) - sum(closes[-9:])
            enter, exit_now = spread > 0, spread <= 0
        if not commands and enter:
            commands.append(order(i, "BUY", qty))
        elif commands and exit_now:
            state = simulate(bars, commands, settings, i)
            if state["orders"][0]["status"] in PENDING:
                commands.append(dict(after=i, action="cancel", order_id=1))
            if state["summary"]["qty"]:
                commands.append(order(i, "SELL", state["summary"]["qty"]))
            break
    return commands


def _tape(bars, cursor, stress, gap, dry):
    # Preserve length, including the unobserved suffix, for the closing expiry rule.
    # Never inspect a price or volume past the cursor.
    result = list(bars)
    for i in range(stress["bar"]-1, cursor):
        b = result[i] = bars[i].copy()
        if gap:
            for field in ("open","high","low","close"):
                b[field] = max(1, (b[field] * (100+stress["gap_pct"]) + 50)//100)
        if dry:
            b["volume"] = b["volume"] * stress["volume_pct"] // 100
    return result


def _stats(name, run):
    s = run["summary"]
    return dict(name=name, pnl=s["pnl"], fees=s["fees"], fills=len(run["fills"]),
                qty=s["qty"], drawdown_pct=s["drawdown_pct"], halted=s["halted"],
                rejected=sum(o["status"] == "REJECTED" for o in run["orders"]))


def frame(bars, cursor, commands, settings, stress, model, quantity):
    """Compare like-for-like simulation assumptions at exactly the same cursor."""
    if len(bars) != 75 or model not in MODELS:
        raise ValueError("Choose a complete session and a valid strategy.")
    if model != "manual" and commands:
        raise ValueError("Manual orders and automatic strategies use separate runs.")
    if any(a["after"] > b["after"] for a, b in zip(commands, commands[1:])):
        raise ValueError("Commands must be in replay order.")
    active = [c for c in commands if c["after"] <= cursor]
    results = {}
    for key in MODELS:
        if key == "manual" and model != "manual":
            continue
        intents = active if key == "manual" else signals(key, bars, cursor, settings, quantity)
        results[key] = simulate(bars, intents, settings, cursor)
        if key == model:
            active_plan = intents
    run = results[model]
    comparisons = [_stats(MODELS[k], v) for k,v in results.items()]
    # Keep signals fixed under stress. A changed price, delay or liquidity cap can
    # turn an otherwise valid exit into a rejection. Report it rather than resizing.
    outcomes = [_stats("Baseline", run)]
    for label, gap, dry, costs in (
        ("Price gap", True, False, False), ("Liquidity", False, True, False),
        ("Execution", False, False, True), ("Combined", True, True, True)):
        tape = _tape(bars, cursor, stress, gap, dry) if gap or dry else bars
        params = settings.copy()
        if costs:
            params["slippage_bps"] += stress["extra_slippage"]
            params["latency"] += stress["extra_latency"]
        outcomes.append(_stats(label, simulate(tape, active_plan, params, cursor)))
    for outcome in outcomes:
        outcome["impact"] = outcome["pnl"] - run["summary"]["pnl"]
    return dict(run, cursor=cursor, bars=bars[:cursor], comparison=comparisons, stress=outcomes)


@lru_cache(maxsize=1)
def example():
    """An interactive timeline of precomputed, fictional results for a saved HTML report."""
    bars = demo("RELIANCE")["2025-02-14"]
    commands = [order(4, "BUY", 20), order(21, "SELL", 8), order(49, "SELL", 12)]
    frames = []
    for cursor in range(1, 76):
        result = frame(bars, cursor, commands, DEFAULTS, STRESS, "manual", 10)
        del result["bars"]
        result["point"] = result.pop("curve")[-1]
        frames.append(result)
    return dict(symbol="RELIANCE", day=bars[0]["time"][:10], source="demo",
                bars=bars, frames=frames, settings=DEFAULTS, stress=STRESS)
