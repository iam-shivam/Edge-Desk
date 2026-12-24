"""Paper estimates for a single account, cash equity product and trading day.

The input is the day's complete list of replayed fills. All money is integer
paise. No settings, account state or external services are read or modified.
See docs/CHARGES.md for rounding, rate sources and limitations.
"""
from collections import defaultdict
from datetime import date


PPM = 1_000_000
PPB = 1_000_000_000
COMPONENTS = ("brokerage", "exchange", "sebi", "gst", "stamp", "stt")


def presets():
    """Return fresh, editable examples. The trade date does not select a rate."""
    common = dict(exchange_ppb=30_700, sebi_ppm=1, gst_ppm=180_000)
    return {
        "delivery": dict(brokerage_ppm=0, brokerage_cap_paise=0,
                         stt_buy_ppm=1000, stt_sell_ppm=1000, stamp_buy_ppm=150, **common),
        "intraday": dict(brokerage_ppm=300, brokerage_cap_paise=2000,
                         stt_buy_ppm=0, stt_sell_ppm=250, stamp_buy_ppm=30, **common),
    }


def labels():
    return {
        "brokerage_ppm": "Brokerage (ppm)",
        "brokerage_cap_paise": "Cap per order (paise, 0 = uncapped)",
        "stt_buy_ppm": "Buy STT (ppm)",
        "stt_sell_ppm": "Sell STT (ppm)",
        "stamp_buy_ppm": "Buy stamp duty (ppm)",
        "exchange_ppb": "Exchange fee (ppb)",
        "sebi_ppm": "SEBI fee (ppm)",
        "gst_ppm": "GST on eligible fees (ppm)",
    }


def validate(settings):
    """Reject partial schedules, unknown fields, floats and JSON booleans."""
    names = labels()
    if not isinstance(settings, dict) or settings.keys() != names.keys():
        raise ValueError("Supply exactly the eight charge settings.")
    for key, label in names.items():
        maximum = PPB if key == "exchange_ppb" else PPM
        if key == "brokerage_cap_paise":
            maximum = 100_000_000
        value = settings[key]
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"{label} must be an integer from 0 to {maximum}.")
    return dict(settings)


def _orders(fills):
    """Validate the replay boundary and group partial fills before capping."""
    orders = defaultdict(list)
    ids = set()
    day = None
    for fill in fills:
        if not isinstance(fill, dict) or not all(
                isinstance(fill.get(k), str) and fill[k].strip()
                for k in ("id", "symbol", "trade_date")):
            raise ValueError("A fill needs an ID, symbol and trade date.")
        if fill["id"] in ids:
            raise ValueError("Duplicate paper fill ID.")
        ids.add(fill["id"])
        if day is None:
            day = date.fromisoformat(fill["trade_date"]).isoformat()
        if fill["trade_date"] != day:
            raise ValueError("Use one ISO trade date per charge calculation.")
        if not all(type(fill.get(k)) is int and fill[k] > 0
                   for k in ("qty", "price", "amount")) or fill["amount"] != fill["qty"] * fill["price"]:
            raise ValueError("Expected positive whole shares and matching price and value in paise.")
        key = fill.get("order_id")
        if not ((type(key) is int and key > 0) or (isinstance(key, str) and key.strip())):
            raise ValueError("A fill needs an order ID.")
        group = orders[str(key)]
        if fill.get("side") not in ("BUY", "SELL") or (group and (
                group[0]["side"] != fill["side"] or group[0]["symbol"] != fill["symbol"])):
            raise ValueError("Each order must have a single symbol and side, BUY or SELL.")
        group.append(fill)
    return orders.values()


def _round(numerator, denominator):
    return (numerator + denominator // 2) // denominator


def _allocate(lines, component, amount, weights):
    """Split a rounded charge by largest remainder, breaking ties by fill ID."""
    if not amount:
        return
    denominator = sum(weights.values())
    residues = []
    left = amount
    for key, weight in weights.items():
        share, remainder = divmod(amount * weight, denominator)
        lines[key][component] = share
        left -= share
        if remainder:
            residues.append((-remainder, key))
    for _, key in sorted(residues)[:left]:
        lines[key][component] += 1


def calculate(fills, settings):
    """Estimate fees and signed net cash for replayed fills in input order."""
    rates = validate(settings)
    fills = list(fills)
    orders = _orders(fills)
    lines = {f["id"]: dict(id=f["id"], turnover=f["amount"], **dict.fromkeys(COMPONENTS, 0))
             for f in fills}
    for group in orders:
        amounts = {f["id"]: f["amount"] for f in group}
        due = _round(sum(amounts.values()) * rates["brokerage_ppm"], PPM)
        cap = rates["brokerage_cap_paise"]
        _allocate(lines, "brokerage", min(due, cap) if cap else due, amounts)

    turnover = {f["id"]: f["amount"] for f in fills}
    purchases = {f["id"]: f["amount"] for f in fills if f["side"] == "BUY"}
    gross = sum(turnover.values())
    _allocate(lines, "exchange", _round(gross * rates["exchange_ppb"], PPB), turnover)
    _allocate(lines, "sebi", _round(gross * rates["sebi_ppm"], PPM), turnover)
    _allocate(lines, "stamp", _round(sum(purchases.values()) * rates["stamp_buy_ppm"], PPM), purchases)
    eligible = {key: line["brokerage"] + line["exchange"] + line["sebi"]
                for key, line in lines.items()}
    _allocate(lines, "gst", _round(sum(eligible.values()) * rates["gst_ppm"], PPM), eligible)

    # Estimate STT by symbol and side to paise, then round the daily total to rupees.
    stt_weights = {}
    by_security = defaultdict(int)
    for fill in fills:
        rate = rates["stt_buy_ppm" if fill["side"] == "BUY" else "stt_sell_ppm"]
        weight = fill["amount"] * rate
        stt_weights[fill["id"]] = weight
        by_security[fill["symbol"], fill["side"]] += weight
    stt = sum(_round(weight, PPM) for weight in by_security.values())
    _allocate(lines, "stt", _round(stt, 100) * 100, stt_weights)

    for fill in fills:
        line = lines[fill["id"]]
        line["total"] = sum(line[k] for k in COMPONENTS)
        cash = fill["amount"] if fill["side"] == "SELL" else -fill["amount"]
        line["net_cash"] = cash - line["total"]
    totals = {k: sum(line[k] for line in lines.values())
              for k in (*COMPONENTS, "turnover", "total", "net_cash")}
    return dict(lines=list(lines.values()), totals=totals)
