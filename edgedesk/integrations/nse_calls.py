"""Read-only, end-of-day watchlist observations from NSE Bhavcopy.

Use only a closed session from the same date for a scheduled report. A direct
query can return a clearly dated prior report. This module does no delivery.
"""
from datetime import date, time, timedelta
from math import isfinite
from statistics import median

from edgedesk.market import nse_mcp
from edgedesk.market.research import SYMS, now


WINDOW = 20
MIN_VOLUME = 1.5
CLOSE = time(15, 30)


def _prepare(report, symbol, cutoff):
    if report.get('symbol') != symbol or report.get('errors'):
        raise ValueError('incomplete NSE response')
    # A missing corporate-action list is different from an explicit empty list.
    events = {date.fromisoformat(row['date']) for row in report['actions']}
    gaps = {date.fromisoformat(x) for x in report['excluded']}
    bars = {}
    for d, o, h, low, c, v in report['bars']:
        day = date.fromisoformat(d)
        if day > cutoff:
            continue
        if day in bars or not all(isfinite(x) for x in (o, h, low, c, v)):
            raise ValueError('duplicate or invalid bar')
        if not (0 < low <= min(o, c) <= max(o, c) <= h and v >= 0):
            raise ValueError('invalid bar')
        bars[day] = (h, low, c, v)
    if not bars:
        raise ValueError('no closed prices')
    return bars, events, gaps


def _check(symbol, source, days):
    bars, events, gaps = source
    if not all(d in bars for d in days) or any(days[0] <= d <= days[-1] for d in gaps):
        return None, 'missing EQ session'
    if any(days[0] <= d <= days[-1] for d in events):
        return None, 'corporate action'
    high, low, _, volume = zip(*(bars[d] for d in days[:-1]))
    _, _, close, qty = bars[days[-1]]
    if min(volume) <= 0 or qty <= 0:
        return None, 'missing volume'
    rv = qty / median(volume)
    if rv < MIN_VOLUME or min(low) <= close <= max(high):
        return None, ''
    side, level = ('UP', max(high)) if close > max(high) else ('DOWN', min(low))
    return dict(symbol=symbol, side=side, level=level, close=close, rv=round(rv, 2)), ''


def _format(day, current, signals, coverage, size):
    head = f'NSE EQ • {day or "date unavailable"} EOD • {coverage}/{size} checked'
    if not coverage:
        return head + ' | Data ya quality checks incomplete. Signal verify nahi hua.'
    lines = [head]
    if day != current.isoformat():
        lines.append('Pichhle session ka record. Aaj ka EOD confirm nahi hua.')
    for signal in signals:
        lines.append('{symbol} {side} • ₹{close:.2f} close • level ₹{level:.2f} • vol {rv:.2f}x'.format(**signal))
    if not signals:
        lines.append('Checked stocks mein koi qualifying breakout nahi mila.')
    lines.append('Close pichhle 20 sessions ke high/low se bahar aur volume ≥1.5x median hona chahiye.')
    if signals:
        lines.append('Agla close UP mein level par/neeche ya DOWN mein level par/upar ho toh setup invalid.')
    lines.append('Sirf EOD research. Koi order nahi.')
    return ' | '.join(lines)


def scan():
    """Return the latest same-date signals. Caller checks today's date before sending.

    Use the union of reported session dates, including missing EQ flags, as a
    watchlist calendar. A common short closure is indistinguishable from a shared
    outage. Suppress longer gaps, unlike a naive last-21-row calculation.
    """
    clock = now()
    today = clock.date()
    closed = clock.time() >= CLOSE
    cutoff = today if closed else today - timedelta(days=1)
    errors, signals, sources, sessions = [], [], {}, set()
    for symbol in SYMS:
        try:
            report = nse_mcp.research(symbol, 3, max_age=600 if closed else 3600)
            bars, actions, gaps = _prepare(report, symbol, cutoff)
            sources[symbol] = bars, actions, gaps
            sessions.update(bars)
            sessions.update(d for d in gaps if d <= cutoff)
        except Exception as exc:
            # Upstream failures are independent. Never include raw responses in chat.
            errors.append(f'{symbol} unavailable ({type(exc).__name__})')

    days = sorted(sessions)[-(WINDOW + 1):]
    day = days[-1].isoformat() if days else ''
    coverage = 0
    if len(days) < WINDOW + 1:
        errors.append('Insufficient history')
    elif (today - days[-1]).days > 7:
        errors.append('History too old')
    elif any((b-a).days > 4 for a, b in zip(days, days[1:])):
        errors.append('Long calendar gap')
    else:
        for symbol, item in sources.items():
            signal, reason = _check(symbol, item, days)
            if reason:
                errors.append(f'{symbol} skipped ({reason})')
                continue
            coverage += 1
            if signal:
                signals.append(signal)
    return dict(date=day, signals=signals, coverage=coverage, errors=errors,
                text=_format(day, today, signals, coverage, len(SYMS)))
