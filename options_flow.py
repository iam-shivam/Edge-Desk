"""Read Monetry Terminal's GET /api/angel/flow without handling broker credentials.

See https://github.com/phadmahadev-ops/monetery-terminal/blob/main/lab/angel.py
and https://zerodha.com/varsity/chapter/max-pain-pcr-ratio/ for the payoff method.
The reported range covers up to six strikes on either side of ATM. The metrics
below are for the displayed paired quotes only. They do not estimate missing OI.
"""
import datetime as dt
import http.client
import json
import math
import re

SYMBOLS = {"NIFTY": 50, "BANKNIFTY": 100}
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _blank(symbol):
    return dict(symbol=symbol, expiry=None, spot=None, pcr=None, maxpain=None,
                rows=[], note="", ok=False, source="Monetry / Angel One", fetched=None)


def _number(value):
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) and abs(n) < 1e15 else None


def _positive(value):
    n = _number(value)
    return n if n is not None and n > 0 else None


def _flow(oi, premium):
    if not oi or not premium:
        return "—"
    if oi > 0:
        return "Long buildup" if premium > 0 else "Short buildup"
    return "Short covering" if premium > 0 else "Long unwinding"


def _row(raw):
    row = {"strike": _positive(raw.get("strike"))}
    for side in ("ce_", "pe_"):
        ltp = _positive(raw.get(side + "ltp"))
        oi = _number(raw.get(side + "oi"))
        # Monetry fills an unavailable quote with zero for both LTP and OI.
        if oi is not None and (oi < 0 or (oi == 0 and ltp is None)):
            oi = None
        change = _number(raw.get(side + "oi_chg")) if oi is not None else None
        if change is not None and change > oi:
            change = None
        move = _number(raw.get(side + "ltp_chg")) if ltp is not None else None
        row[side + "oi"] = oi
        row[side + "iv"] = _positive(raw.get(side + "iv"))
        row[side + "ltp"] = ltp
        row[side + "change"] = change
        row[side + "flow"] = _flow(change, move)
    return row


def _parse(symbol, payload):
    out = _blank(symbol)
    if not isinstance(payload, dict) or not payload.get("ok") or payload.get("symbol") != symbol:
        out["note"] = "No matching chain. Check the Angel One session in Monetry."
        return out
    expiry = str(payload.get("expiry", ""))
    if not re.fullmatch(r"[0-9]{2}[A-Z]{3}[0-9]{4}", expiry):
        out["note"] = "Missing or invalid option expiry from Monetry."
        return out
    out["expiry"] = expiry
    out["spot"] = _positive(payload.get("spot"))
    rows = payload.get("rows")
    if not isinstance(rows, list) or len(rows) > 100 or not out["spot"]:
        out["note"] = "Waiting for spot and near-ATM quotes. Enable Angel One in Monetry."
        return out
    indexed = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        row = _row(raw)
        if row["strike"] is not None:
            indexed[row["strike"]] = row
    rows = sorted(indexed.values(), key=lambda r: r["strike"])
    if not rows or not any(r[s] is not None for r in rows for s in ("ce_oi", "pe_oi", "ce_iv", "pe_iv")):
        out["note"] = "No option quotes yet. Check the Monetry feed and Angel One API access."
        return out
    out.update(rows=rows, ok=True)
    paired = [r for r in rows if r["ce_oi"] is not None and r["pe_oi"] is not None]
    ce = sum(r["ce_oi"] for r in paired)
    pe = sum(r["pe_oi"] for r in paired)
    if ce > 0 and pe > 0 and len(paired) >= 2:
        def payout(price):
            return sum(r["ce_oi"] * max(price - r["strike"], 0) +
                       r["pe_oi"] * max(r["strike"] - price, 0) for r in paired)
        # Lowest candidate wins ties. Common lot size cancels in this comparison.
        out["maxpain"] = min((r["strike"] for r in paired), key=payout)
        out["pcr"] = round(pe / ce, 3)
    out["note"] = (f"PCR and max pain use {len(paired)} of {len(rows)} near-ATM strikes with paired OI. "
                   "OI change is from session open, premium change from prior close. "
                   "IV is as reported. Exchange quote times are unavailable.")
    if out["pcr"] is None:
        out["note"] += " Insufficient two-sided OI for summary metrics."
    return out


def _fetch(symbol):
    # Fixed loopback connection, no proxy, redirects or external credentials.
    conn = http.client.HTTPConnection("127.0.0.1", 8810, timeout=30)
    try:
        conn.request("GET", "/api/angel/flow?symbol=" + symbol)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Unavailable")
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Oversized response")
        return json.loads(data)
    finally:
        conn.close()


def snapshot(symbol="NIFTY"):
    """Read one nearest-expiry snapshot. The first call may warm Monetry's OI cache."""
    symbol = str(symbol).strip().upper()
    if symbol not in SYMBOLS:
        return dict(_blank(""), note="Choose NIFTY or BANKNIFTY.")
    try:
        result = _parse(symbol, _fetch(symbol))
        result["fetched"] = dt.datetime.now(IST).isoformat(timespec="seconds")
        return result
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return dict(_blank(symbol), note="Start Monetry on port 8810 and connect Angel One. "
                    "The first request may take a minute to populate.")


def demo(symbol="NIFTY"):
    """Fictional deterministic fixture. Never used as an automatic fallback."""
    symbol = str(symbol).strip().upper()
    if symbol not in SYMBOLS:
        raise ValueError("Choose NIFTY or BANKNIFTY.")
    step = SYMBOLS[symbol]
    center = step * 500
    rows = []
    for i in range(-6, 7):
        row = {"strike": center + i * step}
        for side, direction in (("ce_", 1), ("pe_", -1)):
            j = i * direction
            row[side + "ltp"] = round(step * (max(-j + direction * 0.2, 0) + 2.2 / (1 + abs(j))), 2)
            row[side + "oi"] = 10000 + (130000 + direction * 8000) // (1 + abs(j - 2))
            row[side + "oi_chg"] = ((j * 17 + 6) % 13 - 5) * 360
            row[side + "ltp_chg"] = ((j * 7 + 2) % 11 - 4) / 2
            row[side + "iv"] = round(12.8 + 0.17 * abs(i) + 0.21 * direction, 2)
        rows.append(row)
    result = _parse(symbol, dict(symbol=symbol, ok=True, expiry="01JAN2030",
                                 spot=center + step * 0.2, rows=rows))
    result.update(source="Synthetic demo", expiry="Demo", note="Fictional data. " + result["note"])
    return result
