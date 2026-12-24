"""One-day trade reconciliation and evidence rules shared by imports and reviews."""
from edgedesk.settlement import charges, posttrade, trade_match
from edgedesk.trading.paper_store import Conflict


def executions(report, day):
    if not report["audit"]["ok"]:
        raise Conflict("Resolve the paper audit failure before comparing executions.")
    if posttrade.iso(day) > report["today"]:
        raise ValueError("Choose a trade date no later than today in India.")
    # Settlement state, marks and unrelated days do not change execution identity.
    keys = ("id", "order_id", "trade_date", "symbol", "side", "qty", "price", "amount")
    return [{k: f[k] for k in keys} for f in reversed(report["fills"]) if f["trade_date"] == day]


def evaluate(fills, rows, settings):
    costs = charges.calculate(fills, settings)
    return dict(trade_match.compare(fills, rows, costs), charges=costs)


def breaks(lines):
    """Map each exception onto the inbox's signed statement-minus-book columns."""
    def values(row, include_fees):
        if not row:
            return 0, 0
        shares = row["qty"] if row["side"] == "BUY" else -row["qty"]
        return shares, -shares * row["price"] - (row["charges"] if include_fees else 0)

    result = []
    for line in lines:
        if line["status"] == "matched":
            continue
        left, right = line["expected"], line["reported"]
        fees = right is None or right["charges"] is not None
        qty, amount = values(left, fees)
        units, cash = values(right, fees)
        row = left or right
        symbol = row["symbol"]
        if "symbol" in line["issues"]:
            symbol = f"{left['symbol']} → {right['symbol']}"
        result.append(dict(symbol=symbol, execution_id=row["execution_id"],
                           order_id=row["order_id"], issues=line["issues"],
                           reason=", ".join(line["issues"]).replace("_", " ").capitalize(),
                           account_qty=qty, statement_qty=units, account_paise=amount,
                           statement_paise=cash, delta_qty=units-qty, delta_paise=cash-amount))
    return result


def corrected_rows(report, batch, body, replacement=None):
    if body.get("approval_id") is not None:
        raise ValueError("Provide a corrected tradebook without a financial approval link.")
    day = batch["trade_date"]
    rows = trade_match.parse(body["csv_text"], day)
    rates = batch["settings"]
    if replacement is not None:
        if (replacement["status"] != "completed" or replacement["trade_date"] != day
                or replacement["settings_version"] <= batch["settings_version"]
                or replacement["summary"]["exceptions"]):
            raise Conflict("Link a matching batch for this date with a newer charge schedule.")
        rates = replacement["settings"]
    result = evaluate(executions(report, day), rows, rates)
    if replacement is not None and replacement["report"]["lines"] != result["lines"]:
        raise Conflict("The linked batch must match these executions and the submitted CSV.")
    if result["summary"]["exceptions"]:
        raise Conflict("The tradebook still differs. Correct the execution exceptions first.")
    old = batch["summary"]
    if old["reported"] > old["charges_omitted"] and result["summary"]["charges_omitted"]:
        raise Conflict("Include charges on all corrected fills to verify the original fee evidence.")
    return rows
