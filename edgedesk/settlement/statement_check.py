"""Compare a normalized statement against one in-memory paper account view.

CSV columns: symbol,qty,amount_inr. CASH carries total cash including
reservations and quantity zero. Each holding carries total whole shares
including sell reservations and total cost basis in rupees. Omit flat symbols.
The caller chooses the account revision. No statement data is persisted.
"""
import csv
import io
import re
from decimal import Decimal, localcontext

MAX_BYTES = 16 * 1024
MAX_ROWS = 100
HEADER = ("symbol", "qty", "amount_inr")


def _parse(text, zero_basis=()):
    if not isinstance(text, str):
        raise ValueError("Expected a UTF-8 CSV statement.")
    try:
        if len(text) > MAX_BYTES or len(text.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Statement exceeds 16 KiB.")
    except UnicodeEncodeError:
        raise ValueError("Expected a UTF-8 CSV statement.") from None

    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    result = {}
    try:
        if tuple(x.strip() for x in next(reader, ())) != HEADER or reader.line_num != 1:
            raise ValueError("Use the header symbol,qty,amount_inr.")
        for line, row in enumerate(reader, 2):
            if line > MAX_ROWS + 1:
                raise ValueError("Use at most 100 data rows.")
            if reader.line_num != line or len(row) != 3:
                raise ValueError(f"Row {line} needs three fields on one line.")
            raw, units, amount = [x.strip(" \t") for x in row]
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9&.-]{0,29}", raw):
                raise ValueError(f"Invalid symbol at row {line}.")
            symbol = raw.upper()
            if symbol in result:
                raise ValueError(f"Duplicate symbol at row {line}.")
            if not re.fullmatch(r"[0-9]{1,10}", units):
                raise ValueError(f"Use a whole quantity at row {line}.")
            qty = int(units)
            if (symbol == "CASH") != (qty == 0):
                raise ValueError(f"Only CASH must have zero quantity at row {line}.")
            if not re.fullmatch(r"[0-9]{1,13}(?:\.[0-9]{1,2})?", amount):
                raise ValueError(f"Use nonnegative rupees with at most two decimals at row {line}.")
            with localcontext() as ctx:
                ctx.prec = 28
                paise = int(Decimal(amount) * 100)
            if symbol != "CASH" and not paise and symbol not in zero_basis:
                raise ValueError(f"Use a positive total holding cost at row {line}.")
            result[symbol] = (qty, paise)
    except csv.Error:
        raise ValueError("Malformed CSV quoting.") from None
    if "CASH" not in result:
        raise ValueError("Include one CASH row with zero quantity.")
    return result


def compare(account, csv_text):
    """Report signed differences in shares and paise, statement minus account."""
    # Shares awarded after the entire original lot was sold have no
    # remaining acquisition cost in this simulated average-cost book.
    statement = _parse(csv_text, {p["symbol"] for p in account["positions"]
                                  if p["qty"] and p["cost"] == 0})
    book = {pos["symbol"]: (pos["qty"], pos["cost"]) for pos in account["positions"]}
    book["CASH"] = (0, account["summary"]["cash"])
    symbols = book.keys() | statement.keys()
    differences = []
    for symbol in sorted(symbols):
        qty, amount = book.get(symbol, (0, 0))
        reported_qty, reported_amount = statement.get(symbol, (0, 0))
        if symbol not in statement:
            reason = "Missing from statement"
        elif symbol not in book:
            reason = "Unexpected position"
        elif qty != reported_qty and amount != reported_amount:
            reason = "Quantity and amount mismatch"
        elif qty != reported_qty:
            reason = "Quantity mismatch"
        elif amount != reported_amount:
            reason = "Amount mismatch"
        else:
            continue
        differences.append(dict(symbol=symbol, reason=reason,
                                account_qty=qty, statement_qty=reported_qty,
                                account_paise=amount, statement_paise=reported_amount,
                                delta_qty=reported_qty - qty, delta_paise=reported_amount - amount))
    return dict(ok=not differences, checked=len(symbols), differences=differences)
