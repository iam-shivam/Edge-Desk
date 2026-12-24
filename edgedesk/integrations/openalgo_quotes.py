"""Optional NSE quote comparison against a separately running OpenAlgo instance.

The key remains in the worker. Only the documented MultiQuotes operation is
supported. The receipt time is local IST, not an exchange timestamp.
https://docs.openalgo.in/api-documentation/v1/data-api/multiquotes
"""
import http.client
import json
import math
import os

from edgedesk.market.research import SYMS, now


_LIMIT = 512 * 1024


def _request(key):
    payload = {
        "apikey": key,
        "symbols": [{"exchange": "NSE", "symbol": s} for s in SYMS],
    }
    conn = http.client.HTTPConnection("127.0.0.1", 5000, timeout=8)
    try:
        conn.request("POST", "/api/v1/multiquotes", json.dumps(payload).encode(),
                     {"Content-Type": "application/json", "Accept": "application/json"})
        with conn.getresponse() as response:
            if response.status != 200:
                return None
            body = response.read(_LIMIT + 1)
            if len(body) > _LIMIT:
                return None
            return json.loads(body)
    finally:
        conn.close()


def _number(value, volume=False):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    if volume:
        return int(number) if number.is_integer() and number <= 2**53 - 1 else None
    return number if number > 0 else None


def _parse(payload):
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return {}
    results = payload.get("results")
    if not isinstance(results, list):
        return {}
    rows = {}
    seen = set()
    for entry in results:
        if not isinstance(entry, dict) or entry.get("exchange") != "NSE":
            continue
        symbol = entry.get("symbol")
        if not isinstance(symbol, str) or symbol not in SYMS:
            continue
        # Never pick an arbitrary price if the same symbol has conflicting rows.
        if symbol in seen:
            rows.pop(symbol, None)
            continue
        seen.add(symbol)
        data = entry.get("data")
        if not isinstance(data, dict) or "error" in entry:
            continue
        last = _number(data.get("ltp"))
        if last is None:
            continue
        prior = _number(data.get("prev_close"))
        pct = (last / prior - 1) * 100 if prior else None
        rows[symbol] = dict(
            symbol=symbol, ltp=last, bid=_number(data.get("bid")),
            ask=_number(data.get("ask")), prev_close=prior,
            volume=_number(data.get("volume"), volume=True),
            change=round(pct, 4) if pct is not None and math.isfinite(pct) else None,
        )
    return rows


def fetch():
    """Return only permitted numeric fields and explicitly list missing tickers."""
    key = os.environ.get("EDGE_OPENALGO_KEY", "").strip()
    quotes = {}
    if key:
        try:
            quotes = _parse(_request(key))
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            # Errors can echo authentication values. Never surface the payload.
            pass
    missing = [s for s in SYMS if s not in quotes]
    if not key:
        status = "Off"
    elif not quotes:
        status = "Unavailable"
    else:
        status = "Partial" if missing else "OK"
    return dict(status=status, received=now().isoformat(timespec="seconds"),
                rows=[quotes[s] for s in SYMS if s in quotes], missing=missing)
