"""Validate announcements and calculate paper benefits from historical deliveries.

No network, wall clock, database or posting calls. The caller provides the
verified posttrade.report and enforces the record-day cutoff before freezing.
"""
import csv
import io
import re

from edgedesk.market.research import SYMS
from edgedesk.settlement import posttrade


MAX_BYTES = 64 * 1024
MAX_ROWS = 100
DATES = ("announcement_date", "ex_date", "record_date", "payment_date")
HEADER = ("reference", "symbol", "kind", *DATES, "amount_inr", "numerator", "denominator")
FIELDS = set(HEADER) - {"amount_inr"} | {"amount"}


def _token(value, field):
    if not isinstance(value, str) or not value.isascii():
        raise ValueError(f"Supply a valid {field}.")
    return value.strip(" \t").upper()


def validate(action):
    """Return fresh, canonical terms. Identity, version and status belong to storage."""
    if not isinstance(action, dict) or action.keys() - FIELDS:
        raise ValueError("Use only announcement terms.")
    reference = _token(action.get("reference"), "reference")
    if not re.fullmatch("[A-Z0-9_-]{1,48}", reference):
        raise ValueError("Use 1–48 letters, digits, underscores or hyphens for the reference.")
    symbol = _token(action.get("symbol"), "symbol")
    if symbol not in SYMS:
        raise ValueError("Choose a symbol from the paper watchlist.")
    kind = _token(action.get("kind"), "action type")
    if kind not in ("DIVIDEND", "BONUS", "SPLIT"):
        raise ValueError("Choose DIVIDEND, BONUS or SPLIT.")
    dates = {key: posttrade.iso(action.get(key)) for key in DATES}
    if list(dates.values()) != sorted(dates.values()):
        raise ValueError("Use announcement, ex, record and payment dates in chronological order.")

    amount = action.get("amount")
    num, den = action.get("numerator"), action.get("denominator")
    if kind == "DIVIDEND":
        if type(amount) is not int or not 1 <= amount <= 100_000_000:
            raise ValueError("Use 1 to 100,000,000 paise per share for a dividend.")
        if num is not None or den is not None:
            raise ValueError("Leave both ratio fields blank for a dividend.")
    else:
        if amount is not None:
            raise ValueError("Leave the dividend amount blank for a split or bonus.")
        if not all(type(v) is int and 1 <= v <= 10_000 for v in (num, den)):
            raise ValueError("Use whole numbers from 1 to 10,000 for both ratio fields.")
        if kind == "SPLIT" and num <= den:
            raise ValueError("For a forward split, new shares must exceed original shares.")
    return dict(reference=reference, symbol=symbol, kind=kind, **dates,
                amount=amount, numerator=num, denominator=den)


def _csv_terms(fields):
    row = dict(zip(HEADER, (v.strip(" \t") for v in fields), strict=True))
    cash = row.pop("amount_inr")
    if cash:
        if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", cash):
            raise ValueError("Enter rupees with up to two decimal places.")
        whole, _, fraction = cash.partition(".")
        row["amount"] = int(whole) * 100 + int(fraction.ljust(2, "0"))
    for key in ("numerator", "denominator"):
        if row[key] and not re.fullmatch(r"[0-9]{1,5}", row[key]):
            raise ValueError("Enter a whole number for the share ratio.")
        row[key] = int(row[key]) if row[key] else None
    return validate(row)


def parse(csv_text):
    """Validate a complete one- or multi-announcement import without side effects."""
    if not isinstance(csv_text, str):
        raise ValueError("Expected UTF-8 announcement CSV.")
    try:
        if len(csv_text) > MAX_BYTES or len(csv_text.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Use at most 64 KiB of announcements.")
    except UnicodeEncodeError as exc:
        raise ValueError("Expected UTF-8 announcement CSV.") from exc
    reader = csv.reader(io.StringIO(csv_text.removeprefix("\ufeff"), newline=""), strict=True)
    rows, seen = [], set()
    try:
        if tuple(v.strip(" \t") for v in next(reader, ())) != HEADER or reader.line_num != 1:
            raise ValueError("Use the announcement CSV header in the specified order.")
        for line, fields in enumerate(reader, 2):
            if len(rows) >= MAX_ROWS:
                raise ValueError("Import at most 100 announcements at once.")
            if reader.line_num != line or len(fields) != len(HEADER):
                raise ValueError(f"Row {line} needs ten fields on one line.")
            try:
                terms = _csv_terms(fields)
            except ValueError as exc:
                raise ValueError(f"Row {line}. {exc}") from exc
            if terms["reference"] in seen:
                raise ValueError(f"Repeated announcement reference on row {line}.")
            seen.add(terms["reference"])
            rows.append(terms)
    except csv.Error:
        raise ValueError("Malformed announcement CSV quoting.") from None
    if not rows:
        raise ValueError("Include at least one announcement.")
    return rows


def _balance(report, terms):
    """Replay deliveries through the record date, independent of current positions."""
    day, symbol = terms["record_date"], terms["symbol"]
    # posttrade.report obtains settled_on from each SETTLE event's effective
    # as_of date. Its fill data also covers legacy batches with only an ID.
    held, unresolved = 0, False
    for fill in report["fills"]:
        if fill["symbol"] != symbol:
            continue
        settled = fill["settled_on"]
        if settled and settled <= day:
            held += fill["qty"] if fill["side"] == "BUY" else -fill["qty"]
        elif fill["due_date"] <= day:
            unresolved = True
    for event in report["events"]:
        if (event["kind"] in ("SPLIT", "BONUS") and event["symbol"] == symbol
                and event["as_of"] <= day and event.get("reference") != terms["reference"]):
            held += event["share_delta"]
    return held, unresolved


def _result(status, reason, held=0, *, shares=0, cash=0, remainder=0, denominator=1):
    return dict(status=status, reason=reason, held=held, share_delta=shares, cash_delta=cash,
                fraction_numerator=remainder, fraction_denominator=denominator)


def evaluate(report, action, *, frozen=None):
    """Calculate a snapshot for one announcement. Only eligible results can be posted."""
    terms = validate(action)
    record = terms["record_date"]
    if not report["audit"]["ok"]:
        return _result("review", "Resolve the settlement audit errors before calculating eligibility.")
    if report["as_of"] > report["today"]:
        return _result("review", "A future settlement projection cannot establish eligibility.")
    if report["today"] < record:
        return _result("scheduled", "Waiting for the record date.")
    if report["as_of"] < record:
        return _result("review", "The settlement report does not cover the record date.")
    held, unresolved = _balance(report, terms)
    if unresolved:
        return _result("review", "A delivery due by the record date was late or remains unsettled.", held)
    if not 0 <= held <= 100_000_000:
        return _result("review", "Check the recorded share balance against the simulation limit.", held)
    if frozen is not None and frozen["held"] != held:
        return _result("review", "The record-date balance differs from the frozen evidence.", held)
    if not held:
        return _result("ineligible", "No delivered shares on the record date.")

    cash = shares = 0
    if terms["kind"] == "DIVIDEND":
        cash = held * terms["amount"]
        if cash > 10**12:
            return _result("review", "Dividend exceeds the paper payment limit.", held)
    else:
        units, remainder = divmod(held * terms["numerator"], terms["denominator"])
        shares = units - held if terms["kind"] == "SPLIT" else units
        if remainder:
            return _result("review", "Fractional entitlement. Review the announced terms before posting.",
                           held, remainder=remainder, denominator=terms["denominator"])
        if held + shares > 100_000_000:
            return _result("review", "The entitlement would exceed 100 million shares.", held)
    if frozen is not None and (frozen["cash_delta"], frozen["share_delta"]) != (cash, shares):
        return _result("review", "The calculated benefit differs from the frozen evidence.", held)
    return _result("eligible", "Verified record-date delivery balance.", held, shares=shares, cash=cash)
