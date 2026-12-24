"""Read-only, single-snapshot European index option research. No order or feed IO."""
import csv
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from io import StringIO
from math import isfinite, sqrt
import re

from edgedesk.derivatives import option_math

IST = timezone(timedelta(hours=5, minutes=30))
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
HEADER = ["expiry", "strike", "ce_ltp", "pe_ltp"]
SYMBOLS = ("NIFTY", "BANKNIFTY")
RATE, DIVIDEND = 6., 1.2  # Illustrative annual percentages, never inferred from a feed.


def _number(x, name, low=0.000001, high=1e8):
    if type(x) not in (float, int) or not low <= x <= high or not isfinite(x):
        raise ValueError(f"{name} must be between {low:g} and {high:g}.")
    return float(x)


def price(kind, spot, strike, days, rate, dividend, iv=None, premium=None):
    """Exactly one of iv (%) for pricing or premium (INR) for inversion."""
    if (iv is None) == (premium is None):
        raise ValueError("Provide either IV or premium.")
    args = (_number(spot, "Spot"), _number(strike, "Strike"),
            _number(days, "Days", 1 / 86400, 3650) / 365,
            _number(rate, "Rate", -25, 100) / 100, _number(dividend, "Yield", -25, 100) / 100)
    if iv is None:
        sigma = option_math.implied_vol(kind, _number(premium, "Premium"), *args)
    else:
        sigma = _number(iv, "IV", .000001, 10000) / 100
    return dict(iv=sigma * 100, **option_math.evaluate(kind, *args, sigma))


def _leg(kind, premium, spot, strike, days, rate, dividend):
    if premium is None:
        return None
    premium = _number(premium, "Premium")
    try:
        return dict(premium=premium, **price(kind, spot, strike, days, rate, dividend, premium=premium))
    except ValueError as exc:
        # Preserve the actual quote for inspection, including failed inversions.
        return dict(premium=premium, iv=None, error=str(exc))


def _build(symbol, spot, when, quotes, rate, dividend, source, simulated=False):
    if symbol not in SYMBOLS:
        raise ValueError("Choose NIFTY or BANKNIFTY.")
    spot = _number(spot, "Spot")
    _number(rate, "Rate", -25, 100)
    _number(dividend, "Yield", -25, 100)
    by_date, seen = {}, set()
    for expiry, strike, call, put in quotes:
        strike = _number(strike, "Strike")
        if (expiry, strike) in seen:
            raise ValueError(f"Duplicate strike {strike:g} for {expiry}.")
        seen.add((expiry, strike))
        if len(seen) > 400:
            raise ValueError("Use at most 400 expiry and strike pairs.")
        end = datetime.combine(expiry, time(15, 30), tzinfo=IST)
        days = (end - when).total_seconds() / 86400
        if not 1 / 86400 <= days <= 3650:
            raise ValueError(f"Expiry {expiry} must be after the snapshot and within 3,650 days.")
        if call is None and put is None:
            raise ValueError("Each row needs at least one positive premium.")
        chain = by_date.setdefault(expiry, dict(expiry=expiry.isoformat(), days=days, rows=[]))
        if len(by_date) > 24:
            raise ValueError("Use at most 24 expiries per snapshot.")
        chain["rows"].append(dict(strike=strike,
                                  ce=_leg("CE", call, spot, strike, days, rate, dividend),
                                  pe=_leg("PE", put, spot, strike, days, rate, dividend)))
    if not by_date:
        raise ValueError("No usable option premiums in this snapshot.")
    chains = [by_date[key] for key in sorted(by_date)]
    for chain in chains:
        chain["rows"].sort(key=lambda row: row["strike"])
    return dict(symbol=symbol, spot=spot, as_of=when.isoformat(timespec="seconds"),
                rate=rate, dividend=dividend, chains=chains, source=source, simulated=simulated)


def from_flow(flow):
    """Use retrieval time as a proxy. Keep only actual nearest-expiry LTPs."""
    if not flow.get("ok") or not flow.get("fetched"):
        raise ValueError("Monetry chain is unavailable.")
    text = flow["expiry"]
    try:
        expiry = date(int(text[5:]), MONTHS.index(text[2:5]) + 1, int(text[:2]))
        fetched = datetime.fromisoformat(flow["fetched"])
        if fetched.tzinfo is None:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Unsupported Monetry timestamp or expiry.") from exc
    quotes = [(expiry, row["strike"], row.get("ce_ltp"), row.get("pe_ltp"))
              for row in flow["rows"] if row.get("ce_ltp") or row.get("pe_ltp")]
    return _build(flow["symbol"], flow["spot"], fetched.astimezone(IST), quotes,
                  RATE, DIVIDEND, "Monetry / Angel One")


def from_csv(symbol, spot, as_of, csv_text, rate, dividend):
    """One symbol, common IST clock. Imports remain in the request and browser."""
    if len(csv_text.encode("utf-8")) > 65536:
        raise ValueError("Use a UTF-8 CSV up to 64 KiB.")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?", as_of):
        raise ValueError("Use YYYY-MM-DDTHH:MM in IST, with optional seconds.")
    try:
        when = datetime.fromisoformat(as_of).replace(tzinfo=IST)
    except ValueError as exc:
        raise ValueError("Invalid snapshot date or time.") from exc
    reader = csv.reader(StringIO(csv_text.removeprefix("\ufeff"), newline=""), strict=True)
    quotes = []
    try:
        if next(reader, []) != HEADER:
            raise ValueError("Expected the CSV header " + ",".join(HEADER))
        for row in reader:
            if not row:
                continue
            if len(row) != 4 or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", row[0]):
                raise ValueError(f"Use a YYYY-MM-DD expiry and four columns on line {reader.line_num}.")
            try:
                expiry = date.fromisoformat(row[0])
                values = [float(x) if x.strip() else None for x in row[1:]]
            except ValueError as exc:
                raise ValueError(f"Invalid date or number on line {reader.line_num}.") from exc
            quotes.append((expiry, *values))
            if len(quotes) > 400:
                raise ValueError("Use at most 400 expiry and strike pairs.")
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV on line {reader.line_num}.") from exc
    return _build(symbol, spot, when, quotes, rate, dividend, "Imported CSV")


@lru_cache(maxsize=1)
def examples():
    """Fictional maturities and skew. No dependency on listed contracts or today's date."""
    when = datetime(2026, 1, 6, 15, 30, tzinfo=IST)
    result = {}
    for symbol, spot, base in (("NIFTY", 25000, .142), ("BANKNIFTY", 50000, .186)):
        quotes = []
        for days in (7, 14, 28, 56, 84):
            for i in range(-8, 9):
                strike = spot + i * (spot // 250)
                x = (strike / spot - 1) / sqrt(days / 365)
                sigma = base + .055 * sqrt(days / 365) - .095 * x + .45 * x*x
                premiums = [round(option_math.evaluate(kind, spot, strike, days / 365,
                                                        RATE / 100, DIVIDEND / 100, sigma)["price"], 2)
                            for kind in ("CE", "PE")]
                quotes.append((when.date() + timedelta(days=days), strike, *premiums))
        result[symbol] = _build(symbol, spot, when, quotes, RATE, DIVIDEND, "Synthetic example", True)
    return result
