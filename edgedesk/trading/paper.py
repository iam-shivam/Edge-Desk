"""Forward-only five-minute paper fills. No broker calls.

Caller supplies closed bars in chronological order, gates signals on live feed
freshness and owns the SQLite transaction. A signal is accepted only for the
newest completed bar. A fill at the next open becomes observable when that bar
closes. Missing intervening bars invalidate a trade instead of inventing fills.
Cash sizing is per trade, without a portfolio-level buying power constraint.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

IST = timezone(timedelta(hours=5, minutes=30))
STEP = timedelta(minutes=5)
HOLD = 6
CAPITAL = Decimal("10000")


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paper_trades (
        symbol TEXT, stamp TEXT, side INTEGER, status TEXT, cost_bp REAL,
        due TEXT, next_bar TEXT, qty INTEGER DEFAULT 0, entry REAL, exit REAL,
        gross REAL, fees REAL, pnl REAL, reason TEXT DEFAULT '',
        PRIMARY KEY(symbol, stamp))""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_active_trade
                  ON paper_trades(symbol) WHERE status IN ('open','pending')""")
    db.execute("""CREATE TABLE IF NOT EXISTS paper_clock (
        symbol TEXT PRIMARY KEY, last_close TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS paper_events (
        symbol TEXT, stamp TEXT, bar_close TEXT, status TEXT, detail TEXT,
        PRIMARY KEY(symbol, stamp, status))""")


def _time(t):
    if isinstance(t, str):
        t = datetime.fromisoformat(t)
    if not isinstance(t, datetime) or t.utcoffset() is None:
        raise ValueError("Paper bars require timezone-aware timestamps")
    return t.astimezone(IST)


def _valid(row):
    try:
        o, h, low, c, v = map(float, row[1:6])
        return (all(map(isfinite, (o, h, low, c, v))) and v > 0
                and 0 < low <= min(o, c) <= max(o, c) <= h)
    except (TypeError, ValueError, OverflowError):
        return False


def _money(amount):
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _event(db, key, at, status, detail):
    db.execute("INSERT INTO paper_events VALUES (?,?,?,?,?)",
               (*key, at.isoformat(), status, detail))


def _void(db, key, at, reason):
    db.execute("""UPDATE paper_trades SET status='void',reason=?
                  WHERE symbol=? AND stamp=?""", (reason, *key))
    _event(db, key, at, "void", reason)


def _advance(db, symbol, latest, rows, trade):
    stamp, side, cost, due, next_bar, qty, entry = trade
    key = (symbol, stamp)
    next_bar, due = _time(next_bar), _time(due)
    while next_bar < latest:
        row = rows.get(next_bar)
        end = next_bar + STEP
        if not row or not _valid(row):
            _void(db, key, end, f"Missing or invalid bar at {next_bar.isoformat()}")
            return
        if entry is None:
            entry = float(row[1])
            qty = int(CAPITAL // Decimal(str(entry)))
            if qty < 1:
                _void(db, key, end, "Entry exceeded ₹10,000 budget")
                return
            db.execute("""UPDATE paper_trades SET status='open',qty=?,entry=?
                          WHERE symbol=? AND stamp=?""", (qty, entry, *key))
            _event(db, key, end, "open", f"{qty} shares at {entry}")
        if end == due:
            close = float(row[4])
            price = Decimal(str(entry))
            gross = _money(side * qty * (Decimal(str(close)) - price))
            fees = _money(qty * price * Decimal(str(cost)) / 10000)
            db.execute("""UPDATE paper_trades SET status='closed',exit=?,gross=?,
                          fees=?,pnl=?,next_bar=NULL WHERE symbol=? AND stamp=?""",
                       (close, float(gross), float(fees), float(gross - fees), *key))
            _event(db, key, end, "closed", f"Exit {close}, estimated costs ₹{fees}")
            return
        next_bar = end
        db.execute("UPDATE paper_trades SET next_bar=? WHERE symbol=? AND stamp=?",
                   (next_bar.isoformat(), *key))


def process(db, symbol, bars, signal=None, cost=10):
    """Advance one symbol. Never replay old signals or enter on the signal bar.

    The input bar timestamp is its start. Signal stamp is its close. The cost
    is round-trip basis points on entry notional, locked at signal time.
    Feed only tradable equity candles with observed positive volume.
    """
    _schema(db)
    if not bars:
        return
    if not 0 <= cost < 10000:
        raise ValueError("Invalid round-trip basis points")
    latest = _time(bars[-1][0]) + STEP
    if latest.minute % 5 or latest.second or latest.microsecond:
        raise ValueError("Expected a five-minute boundary")
    advanced = db.execute("""INSERT INTO paper_clock(symbol,last_close) VALUES (?,?)
        ON CONFLICT(symbol) DO UPDATE SET last_close=excluded.last_close
        WHERE excluded.last_close >= paper_clock.last_close""",
        (symbol, latest.isoformat()))
    if not advanced.rowcount:
        return
    trade = db.execute("""SELECT stamp,side,cost_bp,due,next_bar,qty,entry
        FROM paper_trades WHERE symbol=? AND status IN ('open','pending')""",
        (symbol,)).fetchone()
    if trade:
        rows = {}
        earliest = _time(trade[4])
        for row in reversed(bars):
            t = _time(row[0])
            if t < earliest:
                break
            if t < latest:
                rows[t] = row if t not in rows else None
        _advance(db, symbol, latest, rows, trade)
    if not signal:
        return
    side = signal.get("side")
    if (side not in (1, -1) or isinstance(side, bool)
            or _time(signal.get("stamp")) != latest or not _valid(bars[-1])
            or latest.weekday() >= 5 or not 560 <= latest.hour * 60 + latest.minute <= 900):
        return
    stamp = latest.isoformat()
    if db.execute("SELECT 1 FROM paper_trades WHERE symbol=? AND due>? LIMIT 1",
                  (symbol, stamp)).fetchone():
        return
    db.execute("""INSERT INTO paper_trades
        (symbol,stamp,side,status,cost_bp,due,next_bar) VALUES (?,?,?,'pending',?,?,?)""",
        (symbol, stamp, side, cost, (latest + HOLD * STEP).isoformat(), stamp))
    _event(db, (symbol, stamp), latest, "pending", "Awaiting next five-minute bar")


def overview(db):
    """Closed-trade INR metrics. Group simultaneous closes before measuring loss.

    Drawdown is a positive peak-to-trough amount on realized P&L. It omits open
    risk and invalidated trades, both separately visible in the trade ledger.
    """
    _schema(db)
    rows = db.execute("""SELECT symbol,stamp,side,status,qty,entry,exit,pnl,
        due,cost_bp,gross,fees,reason FROM paper_trades ORDER BY stamp DESC,symbol""")
    names = [col[0] for col in rows.description]
    trades = [dict(zip(names, row)) for row in rows]
    realized = {}
    closed = wins = 0
    for item in trades:
        if item["status"] == "closed":
            t = item["due"]
            amount = round(item["pnl"] * 100)
            realized[t] = realized.get(t, 0) + amount
            closed += 1
            wins += amount > 0
    peak = drawdown = net = 0
    for t in sorted(realized):
        net += realized[t]
        peak = max(peak, net)
        drawdown = max(drawdown, peak - net)
    return dict(trades=trades, net=net / 100, drawdown=drawdown / 100, closed=closed,
                win=round(100 * wins / closed, 2) if closed else 0.0)
