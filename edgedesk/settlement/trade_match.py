"""One-day external tradebook comparison against replayed paper fills.

CSV money is in rupees. All normalized data uses integer paise. An execution
reference is authoritative. Without one we compare individual executions of
the given order, never a net quantity, average price or total consideration.
"""
import csv
import io
import re
from collections import defaultdict
from datetime import date


HEADER = ("trade_date", "execution_id", "order_id", "symbol", "side", "qty",
          "price_inr", "charges_inr")
MAX_BYTES = 256 * 1024
MAX_ROWS = 2000
# Both legs and a signed statement-minus-book delta must fit a JS integer.
_LEG_LIMIT = (2**53 - 1) // 2
_REF = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,63}")
_SYMBOL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9&.-]{0,29}")
_MONEY = re.compile(r"[0-9]{1,13}(?:\.[0-9]{1,2})?")


def _day(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("Use a trade date formatted YYYY-MM-DD.")


def _paise(value, field, line):
    if not _MONEY.fullmatch(value):
        raise ValueError(f"Row {line} needs {field} in rupees with at most two decimals.")
    whole, _, fraction = value.partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def _row(fields, trade_date, line):
    day, ref, order, symbol, side, qty, price, charges = fields
    if day != trade_date:
        raise ValueError(f"Row {line} must be for the selected trade date.")
    if not _REF.fullmatch(order) or (ref and not _REF.fullmatch(ref)):
        raise ValueError(f"Row {line} needs a valid order ID and optional execution ID.")
    if not _SYMBOL.fullmatch(symbol):
        raise ValueError(f"Invalid symbol on row {line}.")
    if not side.isascii() or side.upper() not in ("BUY", "SELL"):
        raise ValueError(f"Use BUY or SELL on row {line}.")
    if not re.fullmatch(r"[0-9]{1,10}", qty) or int(qty) == 0:
        raise ValueError(f"Row {line} needs a positive whole share quantity.")
    price = _paise(price, "price", line)
    if not price:
        raise ValueError(f"Row {line} needs a positive trade price.")
    fee = _paise(charges, "charges", line) if charges else None
    if int(qty) * price + (fee or 0) > _LEG_LIMIT:
        raise ValueError(f"The gross value including fees on row {line} is too large.")
    return dict(trade_date=day, execution_id=ref, order_id=order, symbol=symbol.upper(),
                side=side.upper(), qty=int(qty), price=price, charges=fee)


def _sort_key(row):
    return (row["order_id"], row["execution_id"], row["symbol"], row["side"],
            row["qty"], row["price"], -1 if row["charges"] is None else row["charges"])


def _check_size(text):
    if not isinstance(text, str):
        raise ValueError("Expected UTF-8 tradebook CSV text.")
    try:
        if len(text) > MAX_BYTES or len(text.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Tradebook exceeds 256 KiB.")
    except UnicodeEncodeError:
        raise ValueError("Expected UTF-8 tradebook CSV text.") from None


def parse(text, trade_date):
    """Canonicalize a CSV for comparison and retry detection. Keep duplicates."""
    _day(trade_date)
    _check_size(text)
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    rows = []
    try:
        if tuple(v.strip(" \t") for v in next(reader, ())) != HEADER or reader.line_num != 1:
            raise ValueError("Use the tradebook header " + ",".join(HEADER) + ".")
        for line, fields in enumerate(reader, 2):
            if len(rows) >= MAX_ROWS:
                raise ValueError(f"Use at most {MAX_ROWS} external trades per day.")
            if reader.line_num != line or len(fields) != len(HEADER):
                raise ValueError(f"Row {line} needs eight fields on one line.")
            rows.append(_row([v.strip(" \t") for v in fields], trade_date, line))
    except csv.Error:
        raise ValueError("Malformed tradebook CSV quoting.") from None
    return sorted(rows, key=_sort_key)


def _inr(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected a nonnegative integer amount in paise.")
    return f"{value // 100}.{value % 100:02d}"


def _book(fills, charges):
    """Index by replay ID, even when fee lines are returned in another order."""
    if len(fills) > MAX_ROWS:
        raise ValueError(f"Use at most {MAX_ROWS} paper executions per day.")
    day = _day(fills[0]["trade_date"]) if fills else None
    fees = {line["id"]: line["total"] for line in charges["lines"]}
    if len(fees) != len(charges["lines"]):
        raise ValueError("Duplicate execution in the charge report.")
    book = {}
    for line, fill in enumerate(fills, 2):
        ref = fill["id"]
        if not ref or ref not in fees or ref in book:
            raise ValueError("Paper executions need unique IDs and corresponding charges.")
        # The same allowlist protects both CSV directions, including fields
        # from historical or manually seeded books opened in spreadsheets.
        fields = (fill["trade_date"], ref, str(fill["order_id"]), fill["symbol"],
                  fill["side"], str(fill["qty"]), _inr(fill["price"]), _inr(fees[ref]))
        book[ref] = _row(fields, day, line)
    if len(book) != len(fees):
        raise ValueError("Unexpected execution in the charge report.")
    return book


def export(fills, charges):
    """Return a validated CSV template populated with the day's paper trades."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HEADER)
    for row in _book(fills, charges).values():
        writer.writerow((row["trade_date"], row["execution_id"], row["order_id"],
                         row["symbol"], row["side"], row["qty"],
                         _inr(row["price"]), _inr(row["charges"])))
    result = buffer.getvalue()
    _check_size(result)
    return result


def _line(expected, reported, method, *flags):
    issues = list(flags)
    if expected and reported:
        for name in ("order_id", "symbol", "side", "qty", "price", "charges"):
            if reported[name] is not None and expected[name] != reported[name]:
                issues.append(name)
    return dict(status="exception" if issues else "matched", match_by=method,
                issues=issues, expected=expected, reported=reported)


def _groups(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def _partials(expected, reported):
    """Unreferenced fills must be attributable within a single order.

    Never use the fee being verified as evidence of identity. Never zip
    ambiguous rows together. Account for each input once on its own side.
    """
    def economics(row):
        return row["symbol"], row["side"], row["qty"], row["price"]

    left, right = _groups(expected, economics), _groups(reported, economics)
    for key in sorted(left.keys() & right.keys()):
        book, statement = left.pop(key), right.pop(key)
        if len(book) == len(statement) == 1:
            yield _line(book[0], statement[0], "order_id")
        else:
            for row in book:
                yield _line(row, None, "order_id", "ambiguous")
            for row in statement:
                extra = ["duplicate"] if len(statement) > len(book) else []
                yield _line(None, row, "order_id", "ambiguous", *extra)
    book = [row for group in left.values() for row in group]
    statement = [row for group in right.values() for row in group]
    if len(book) == len(statement) == 1:
        # Only one possible pair remains. Preserve price and quantity breaks.
        yield _line(book[0], statement[0], "order_id")
        return
    for row in book:
        yield _line(row, None, "order_id", "ambiguous" if statement else "missing")
    for row in statement:
        yield _line(None, row, "order_id", "ambiguous" if book else "unexpected")


def compare(fills, rows, charges):
    """Compare normalized rows to a one-day book without changing any inputs.

    Exception counts refer to displayed lines. Unpairable evidence is shown
    separately on each side. Blank reported charges waive only the fee check.
    """
    book = _book(fills, charges)
    if fills and any(row["trade_date"] != fills[0]["trade_date"] for row in rows):
        raise ValueError("Statement and paper trades must share one date.")
    by_id = _groups(sorted(rows, key=_sort_key), lambda row: row["execution_id"])
    anonymous = by_id.pop("", [])
    lines = []
    for ref in sorted(by_id):
        reported = by_id[ref]
        expected = book.pop(ref, None)
        flags = []
        if len(reported) > 1:
            flags.append("duplicate")
        if not expected:
            flags.append("unexpected")
        for index, row in enumerate(reported):
            lines.append(_line(expected if index == 0 else None, row, "execution_id", *flags))

    def order(row):
        return row["order_id"]

    remaining = _groups(sorted(book.values(), key=_sort_key), order)
    unreferenced = _groups(anonymous, order)
    for key in sorted(remaining.keys() | unreferenced.keys()):
        if key in unreferenced:
            lines.extend(_partials(remaining[key], unreferenced[key]))
        else:
            lines.extend(_line(row, None, "execution_id", "missing") for row in remaining[key])
    matched = sum(line["status"] == "matched" for line in lines)
    checked = sum(1 for line in lines if line["expected"] and line["reported"]
                  and line["reported"]["charges"] is not None)
    summary = dict(matched=matched, exceptions=len(lines) - matched, expected=len(fills),
                   reported=len(rows), charges_checked=checked,
                   charges_omitted=sum(row["charges"] is None for row in rows))
    return dict(summary=summary, lines=lines)
