"""Read-only quotes and a separate fictional ticker. No dependency on the OMS."""
from datetime import datetime, timedelta
import json
import logging
import os
from random import Random
from struct import unpack_from
from urllib.parse import urlencode

from edgedesk.market.research import SYMS, IST, now
from edgedesk.trading.paper_seed import opening

TOKENS = {v: k for k, v in SYMS.items()}
DEMO = "Simulation"
KITE = "Kite WebSocket"
ANGEL = "Angel One / Monetry"
PUBLIC = "NSE snapshot"
POLL = "Kite CLI snapshot"
TTL = {DEMO: 6, KITE: 15, ANGEL: 15, PUBLIC: 360, POLL: 90}


def stamp(t):
    return t.astimezone(IST).isoformat(timespec="milliseconds")


def event(feed, symbol, price, at, received, volume=None, extra=""):
    """Return only whitelisted market fields. Reject invalid dates, quantities and prices."""
    if (feed not in TTL or symbol not in SYMS or type(price) is not int
            or not 0 < price <= 100_000_000 or at.tzinfo is None or received.tzinfo is None
            or at > received + timedelta(seconds=5)
            or volume is not None and (type(volume) is not int or not 0 <= volume < 2**32)):
        raise ValueError("Invalid quote")
    ts = stamp(at)
    return dict(type="quote", key=f"{feed}:{symbol}:{ts}:{price}:{volume}:{extra}",
                feed=feed, symbol=symbol, price=price, volume=volume, at=ts,
                received=stamp(received), simulated=feed == DEMO, delayed=feed in (PUBLIC, POLL))


class DemoTape:
    """Independent marks. Never changes the prices used to fill manual orders."""
    def __init__(self, seed=73):
        self.rng = Random(seed)
        self.prices = opening()["quotes"]

    def step(self, t):
        for symbol, base in list(self.prices.items()):
            move = round(base * self.rng.gauss(0, 0.00039) / 5) * 5
            price = max(100, base + move)
            self.prices[symbol] = price
            yield event(DEMO, symbol, price, t, t, self.rng.randint(1, 650))


def example():
    """Saved examples use exactly the same quote generator without a socket."""
    tape = DemoTape()
    end = datetime(2025, 2, 14, 15, 30, tzinfo=IST)
    events = []
    for remaining in reversed(range(24)):
        for row in tape.step(end - timedelta(seconds=remaining)):
            events.append(dict(row, seq=len(events)+1))
    return dict(source="demo", session="sample", cursor=len(events), gap=False, at=stamp(end),
                feed_status="Fictional saved example", events=events,
                quotes=[dict(row, stale=False) for row in events[-len(SYMS):]],
                bus=dict(mode="memory", connected=False, capacity=512, cursor=len(events),
                         published=len(events), duplicates=0, queued=0, mirrored=0, processed=0,
                         dropped=0, errors=0, last_error=""),
                reconciliation=dict(ok=None, revision=0, decisions=0, postings=0,
                                    errors=[], at=None))


def decode_kite(frame, received):
    """Kite Connect full-mode NSE equity frames. Ignore text order updates and heartbeats."""
    if not isinstance(frame, bytes) or len(frame) <= 1:
        return []
    count, = unpack_from("!H", frame, 0)
    offset = 2
    quotes = []
    for _ in range(count):
        if offset + 2 > len(frame):
            raise ValueError("Missing packet length")
        length, = unpack_from("!H", frame, offset)
        offset += 2
        if offset + length > len(frame) or not length:
            raise ValueError("Incomplete packet")
        if length == 184:
            token, price, qty = unpack_from("!III", frame, offset)
            timestamp, = unpack_from("!I", frame, offset+60)
            volume_day, = unpack_from("!I", frame, offset+16)
            if token in TOKENS and timestamp and price:
                quotes.append(event(KITE, TOKENS[token], price,
                    datetime.fromtimestamp(timestamp, IST), received, qty, volume_day))
        offset += length
    if offset != len(frame):
        raise ValueError("Unexpected quote bytes")
    return quotes


def kite_loop(stop, publish, status):
    """Subscribe to watchlist quotes only. Keep access tokens out of the event stream."""
    from websockets.sync.client import connect
    params = urlencode({"api_key": os.environ["EDGE_KITE_API_KEY"],
                        "access_token": os.environ["EDGE_KITE_ACCESS_TOKEN"]})
    # The API uses a query-string token. Never log URLs or frame contents.
    quiet = logging.getLogger("edgedesk.kite.private")
    quiet.disabled = True
    backoff = 1
    while not stop.is_set():
        try:
            status("Connecting to Kite WebSocket")
            with connect("wss://ws.kite.trade?" + params, logger=quiet, open_timeout=7,
                         close_timeout=2, max_size=1_048_576, proxy=None) as sock:
                sock.send(json.dumps({"a":"subscribe","v":list(SYMS.values())}))
                sock.send(json.dumps({"a":"mode","v":["full",list(SYMS.values())]}))
                status("Kite connected · waiting for full quotes")
                idle = 0
                while not stop.is_set():
                    try:
                        frame = sock.recv(timeout=1)
                    except TimeoutError:
                        idle += 1
                        if idle >= 20:
                            break
                        continue
                    idle = 0
                    if isinstance(frame, str):
                        if json.loads(frame).get("type") == "error":
                            raise ValueError("Subscription failed")
                        continue
                    for item in decode_kite(frame, now()):
                        if publish(item):
                            status("Kite WebSocket · receiving quotes")
                            backoff = 1
        except Exception:
            pass  # Third-party exceptions may contain the authenticated URL.
        status("Kite disconnected · check access and session · reconnecting")
        stop.wait(backoff)
        backoff = min(backoff * 2, 60)
