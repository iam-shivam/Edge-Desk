"""Validate regular five-minute NSE sessions. This module never fetches data.

Input prices are rupees. Each output bar has an ISO start time in IST, integer
paise and a whole share volume. Incomplete or irregular feed days are omitted
as a unit. A CSV must contain exactly one complete day in chronological order.
"""
import csv
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from io import StringIO
import re

from edgedesk.market import research


HEADER = ("time", "open", "high", "low", "close", "volume")
MAX_BYTES = 32768
BAR_COUNT = 75
START = time(9, 15)
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::00)?(?:\+05:30)?")
_PRICE = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")
_VOLUME = re.compile(r"[0-9]{1,13}")
_MIN_INR = Decimal("0.01")


def _ist(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Provide a timestamp with its time zone.")
    return value.astimezone(research.IST)


def _inr(value):
    if type(value) in (float, int):
        value = Decimal(str(value))
    if type(value) is not Decimal or not value.is_finite() or not _MIN_INR <= value <= 1_000_000:
        raise ValueError("Each OHLC price must be between INR 0.01 and 1,000,000.")
    return value


def _bar(row):
    stamp, *values, volume = row
    if len(values) != 4:
        raise ValueError("Expected four OHLC prices.")
    if (type(volume) not in (int, float) or not 0 <= volume <= 10**12 or
            int(volume) != volume):
        raise ValueError("Expected whole share volume between 0 and 1,000,000,000,000.")
    prices = [_inr(v) for v in values]
    op, high, low, close = prices
    if not low <= min(op, close) <= max(op, close) <= high:
        raise ValueError("OHLC prices are inconsistent.")
    paise = [int((v * 100).to_integral_value(rounding=ROUND_HALF_UP)) for v in prices]
    return dict(zip(HEADER, [stamp.isoformat(), *paise, int(volume)], strict=True))


def _session(rows, cutoff):
    if len(rows) != BAR_COUNT:
        raise ValueError("Use exactly 75 consecutive five-minute bars for a single session.")
    day = rows[0][0].date()
    start = datetime.combine(day, START, tzinfo=research.IST)
    if day.weekday() > 4:
        raise ValueError("Replay supports regular weekday sessions only.")
    if start + BAR_COUNT * research.STEP > cutoff:
        raise ValueError("The session must have closed by the replay clock.")
    result = []
    for i, row in enumerate(rows):
        expected = start + i * research.STEP
        if row[0] != expected:
            raise ValueError(f"Expected bar {i+1} at {expected.isoformat()} without gaps or repeats.")
        result.append(_bar(row))
    return result


def sessions(raw_bars, now):
    """Group research.fetch rows by IST day. Preserve order and detect duplicates."""
    cutoff = _ist(now)
    groups = {}
    for row in raw_bars:
        if not isinstance(row, (tuple, list)) or not row:
            raise ValueError("A feed bar needs a timestamp.")
        stamp = _ist(row[0])
        groups.setdefault(stamp.date().isoformat(), []).append([stamp, *row[1:]])
    result = {}
    for day, rows in sorted(groups.items()):
        try:
            result[day] = _session(rows, cutoff)
        except ValueError:
            # Never compress missing time or fabricate a price/volume to bridge a gap.
            continue
    return result


def parse_csv(csv_text, now):
    """Read one strict 32 KiB UTF-8 CSV. Naive CSV timestamps denote IST."""
    if not isinstance(csv_text, str) or len(csv_text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Use a UTF-8 CSV no larger than 32 KiB.")
    reader = csv.reader(StringIO(csv_text.removeprefix("\ufeff"), newline=""), strict=True)
    rows = []
    try:
        if tuple(next(reader, ())) != HEADER:
            raise ValueError("Expected CSV header " + ",".join(HEADER))
        for row in reader:
            if len(rows) == BAR_COUNT:
                raise ValueError("A session cannot exceed 75 bars.")
            line = reader.line_num
            if len(row) != 6 or not _STAMP.fullmatch(row[0]):
                raise ValueError(f"Expected six fields and YYYY-MM-DDTHH:MM in IST on line {line}.")
            try:
                stamp = datetime.fromisoformat(row[0]).replace(tzinfo=research.IST)
            except ValueError as exc:
                raise ValueError(f"Invalid date or time on line {line}.") from exc
            if not all(_PRICE.fullmatch(v) for v in row[1:5]):
                raise ValueError(f"Use INR prices with up to two decimal places on line {line}.")
            if not _VOLUME.fullmatch(row[5]):
                raise ValueError(f"Expected nonnegative whole share volume on line {line}.")
            rows.append([stamp, *map(Decimal, row[1:5]), int(row[5])])
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV on line {reader.line_num}.") from exc
    return _session(rows, _ist(now))


@lru_cache(maxsize=len(research.SYMS))
def _fictional_sessions(symbol):
    return sessions(research.demo(symbol), datetime.max.replace(tzinfo=research.IST))


def demo(symbol):
    """Generate fictional data on demand. Never replace a missing feed with it."""
    if not isinstance(symbol, str) or symbol not in research.SYMS:
        raise ValueError("Choose a watchlist stock.")
    return {day: [bar.copy() for bar in rows] for day, rows in _fictional_sessions(symbol).items()}
