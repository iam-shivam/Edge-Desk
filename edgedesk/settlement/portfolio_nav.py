"""Gross paper NAV from a verified settlement report, in integer paise.

Keep cash and securities on a trade-date basis. A delivery moves an amount
between settled and outstanding columns without creating investment income.
Valuations never update the order book, market data or settlement events.
"""
from collections import Counter
from datetime import datetime
from decimal import Decimal, localcontext
from math import isfinite

from edgedesk.settlement import posttrade
from edgedesk.trading.oms_core import IST


def _check_precision(data):
    """Do not pass lossy integer amounts or non-finite ratios to the browser."""
    if isinstance(data, (dict, list)):
        for value in data.values() if isinstance(data, dict) else data:
            _check_precision(value)
    elif type(data) is int and abs(data) > 2**53 - 1:
        raise ValueError("Valuation exceeds the exact integer range for the dashboard.")
    elif isinstance(data, float) and not isfinite(data):
        raise ValueError("Return index exceeds the display range.")


def _mark(symbol, holding, quotes, marks, day, demo, warnings):
    """Prefer explicit valuation marks. Do not multiply raw prices by bonus units."""
    if not holding["qty"]:
        return None, "closed", None
    if symbol in marks:
        return marks[symbol], "manual", None
    if holding["extra_qty"]:
        warnings.append(f"{symbol} needs a price adjusted for splits or bonus shares.")
        return None, "adjusted_required", None
    quote = quotes.get(symbol) or {}
    price, stamp = quote.get("price"), quote.get("at")
    if type(price) is not int or not 0 < price <= 100_000_000:
        warnings.append(f"Enter a price for {symbol}. No valid paper quote is available.")
        return None, "missing", None
    try:
        at = datetime.fromisoformat(stamp)
        dated = at.astimezone(IST).date().isoformat() if at.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        dated = None
    if (quote.get("fresh") is False or (dated and dated > day)
            or (not demo and dated != day) or (stamp and not dated)):
        warnings.append(f"{symbol} needs a price for {day}. Check the quote timestamp.")
        return None, "stale", stamp
    if demo and dated != day:
        warnings.append(f"{symbol} uses a simulated price from {dated or 'an undated quote'}.")
    return price, "simulated" if demo else "quote", stamp


def _income(report, entitlements, warnings):
    """Only accrue confirmed, unposted cash rights. Settlement owns paid income."""
    paid, accrued, posted, seen = Counter(), Counter(), set(), set()
    manual = set()
    blocked = False
    for event in report["events"]:
        if event["kind"] == "DIVIDEND":
            paid[event["symbol"]] += event["cash_delta"]
            if not event.get("reference"):
                manual.add((event["symbol"], event["as_of"]))
        if event.get("reference"):
            posted.add(event["reference"])
    day = report["as_of"]
    for item in entitlements:
        if item["status"] not in ("frozen", "approved") or item["record_date"] > day:
            continue
        symbol, ref = item["symbol"], item.get("reference")
        if ref and (ref in posted or ref in seen):
            warnings.append(f"{symbol} has a repeated entitlement reference. Counted once.")
            continue
        if ref:
            seen.add(ref)
        if item["kind"] == "DIVIDEND":
            if (symbol, item["payment_date"]) in manual or (symbol, day) in manual:
                warnings.append(f"Check the existing {symbol} dividend before accruing a second benefit.")
                blocked = True
                continue
            cash = item["cash_delta"]
            if type(cash) is not int or cash < 0:
                raise ValueError("Expected a nonnegative cash entitlement in paise.")
            accrued[symbol] += cash
            if item["payment_date"] < day and cash:
                warnings.append(f"{symbol} has an overdue dividend receivable.")
        elif item["kind"] in ("SPLIT", "BONUS"):
            warnings.append(f"Complete the outstanding {symbol} share entitlement before saving NAV.")
            blocked = True
    if sum(paid.values()) != report["summary"]["dividends"]:
        raise ValueError("Dividend history differs from the settled book.")
    return paid, accrued, blocked


def _book(report):
    """Replay outstanding fills against delivered cost using settlement rounding."""
    positions = {p["symbol"]: dict(p) for p in report["positions"]}
    trade_cash = Counter()
    due = Counter()
    for fill in reversed(report["fills"]):
        symbol, side = fill["symbol"], fill["side"]
        trade_cash[symbol] += fill["amount"] if side == "SELL" else -fill["amount"]
        if fill["status"] != "SETTLED":
            posttrade._deliver(positions[symbol], fill)
            due[side] += fill["amount"]
    summary = report["summary"]
    if (due["BUY"], due["SELL"]) != (summary["payable"], summary["receivable"]):
        raise ValueError("Outstanding transactions differ from the settled book.")
    for symbol, position in positions.items():
        if position["settled_qty"] != position["qty"]:
            raise ValueError("The settled and pending quantities do not reconcile.")
        position["qty"] += position["extra_qty"]
        position["cost"] = position["settled_cost"]
        # With average cost, proceeds minus total purchases plus remaining cost
        # equals cumulative realized gains, including positions since closed.
        position["realized"] = trade_cash[symbol] + position["cost"]
    return positions


def _ratio(numerator, denominator):
    return round(100 * numerator / denominator, 8) if denominator > 0 else None


def _linked(periods):
    """Chain unrounded cash-adjusted subperiods. Measure drawdown on that index."""
    with localcontext() as ctx:
        ctx.prec = 40
        index = peak = Decimal(100)
        worst = drawdown = Decimal(0)
        for period in periods:
            start = period["start_nav"]
            if start <= 0 or period["pnl"] < -start:
                return dict(index=None, total_return_pct=None, drawdown_pct=None, max_drawdown_pct=None)
            index = index * (start + period["pnl"]) / start
            peak = max(index, peak)
            drawdown = (index - peak) * 100 / peak
            worst = min(worst, drawdown)
        return {key: float(round(value, 8)) for key, value in
                dict(index=index, total_return_pct=index - 100,
                     drawdown_pct=drawdown, max_drawdown_pct=worst).items()}


def _performance(current, history):
    previous = history[-1] if history else None
    start = previous["nav"] if previous else current["initial"]
    flow = current["adjustments"] - (previous["adjustments"] if previous else 0)
    pnl = current["nav"] - start - flow
    opening = {p["symbol"]: p for p in previous["positions"]} if previous else {}
    rows = []
    for row in current["positions"]:
        prior = opening.get(row["symbol"], {})
        parts = {key: row[key] - prior.get(key, 0) for key in ("realized", "unrealized", "income")}
        price = parts["realized"] + parts["unrealized"]
        gain = price + parts["income"]
        rows.append(dict(parts, symbol=row["symbol"], price_pnl=price, pnl=gain,
                         contribution_pct=_ratio(gain, start)))
    if sum(r["pnl"] for r in rows) != pnl:
        raise ValueError("Symbol contributions do not match the change in portfolio value.")
    totals = {k: sum(r[k] for r in rows) for k in ("realized", "unrealized", "price_pnl", "income")}
    period = dict(totals, start_date=previous["as_of"] if previous else None, start_nav=start,
                  flow=flow, pnl=pnl, return_pct=_ratio(pnl, start), attribution=rows)
    period.update(_linked([h["performance"] for h in history] + [period]))
    return period


def calculate(report, quotes, entitlements, marks=None, history=()):
    """Calculate a preview. Only complete valuations may be saved as snapshots.

    History must contain prior complete snapshots for this book, oldest first.
    Replacing a same-day valuation uses the previous date as its baseline.
    """
    marks = {} if marks is None else marks
    if not isinstance(marks, dict) or any(
            type(v) is not int or not 0 < v <= 100_000_000 for v in marks.values()):
        raise ValueError("Enter positive prices up to INR 1,000,000, in integer paise.")
    day, summary = report["as_of"], report["summary"]
    history = list(history)
    if any(not h["complete"] or h["as_of"] >= day or h["initial"] != summary["initial"]
           or (i and h["as_of"] <= history[i-1]["as_of"]) for i, h in enumerate(history)):
        raise ValueError("Use earlier, complete portfolio snapshots in chronological order.")
    if not report["audit"]["ok"]:
        raise ValueError("Resolve the financial audit discrepancy before valuing the portfolio.")

    warnings = []
    positions = _book(report)
    if set(marks) - {symbol for symbol, p in positions.items() if p["qty"]}:
        raise ValueError("Specify prices only for instruments held on the valuation date.")
    paid, accrued, blocked = _income(report, entitlements, warnings)
    if (set(paid) | set(accrued)) - positions.keys():
        raise ValueError("Dividend symbol missing from the account history.")
    demo = report["source"] == "demo"
    if day > report["today"]:
        warnings.append("The simulated settlement date is ahead of today.")
    rows = []
    for symbol, p in sorted(positions.items()):
        mark, source, stamp = _mark(symbol, p, quotes, marks, day, demo, warnings)
        value = mark * p["qty"] if mark is not None else (None if p["qty"] else 0)
        income = paid[symbol] + accrued[symbol]
        unrealized = value - p["cost"] if value is not None else None
        price = p["realized"] + unrealized if unrealized is not None else None
        rows.append(dict(symbol=symbol, qty=p["qty"], delivered_qty=p["delivered_qty"],
                         pending_qty=p["qty"] - p["delivered_qty"], extra_qty=p["extra_qty"],
                         mark=mark, mark_source=source, mark_at=stamp, market_value=value,
                         cost=p["cost"], realized=p["realized"], unrealized=unrealized, price_pnl=price,
                         dividends=paid[symbol], dividend_receivable=accrued[symbol], income=income,
                         pnl=price + income if price is not None else None))

    cash = summary["settled_cash"] + summary["receivable"] - summary["payable"]
    if cash != summary["cash"] + summary["dividends"] + summary["adjustments"]:
        raise ValueError("Cash and pending settlements do not reconcile.")
    complete = not blocked and all(r["market_value"] is not None for r in rows)
    totals = {k: sum(r[k] for r in rows) if complete else None
              for k in ("market_value", "unrealized", "price_pnl", "pnl")}
    balance = {k: summary[k] for k in ("initial", "settled_cash", "receivable", "payable",
                                       "dividends", "adjustments")}
    outstanding = sum(accrued.values())
    value = cash + totals["market_value"] + outstanding if complete else None
    result = dict(balance, **totals, as_of=day, revision=report["revision"], version=report["version"],
                  complete=complete, warnings=warnings, nav=value, net_cash=cash,
                  dividend_receivable=outstanding, income=summary["dividends"] + outstanding,
                  realized=sum(r["realized"] for r in rows), cost=sum(r["cost"] for r in rows),
                  positions=rows, performance=None)
    if complete:
        if result["initial"] + result["adjustments"] + result["pnl"] != value:
            raise ValueError("NAV does not reconcile with capital, flows and investment P&L.")
        result["performance"] = _performance(result, history)
        if result["performance"]["index"] is None:
            warnings.append("Linked return unavailable because the return base was exhausted.")
    _check_precision(result)
    return result
