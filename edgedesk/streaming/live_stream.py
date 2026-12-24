"""Bounded read-only market and account events for a single local worker."""
from datetime import datetime
import logging
import os
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from edgedesk.streaming.market_pipe import ANGEL, KITE, POLL, PUBLIC, TTL, DemoTape, event, stamp, kite_loop
from edgedesk.trading.paper_seed import paise
from edgedesk.market.research import IST, SYMS, now
from edgedesk.streaming.stream_bus import EventBus

log = logging.getLogger("uvicorn.error")


class LiveStream:
    def __init__(self, store, *, bus=None, clock=now):
        self.store, self.source, self.clock = store, store.source, clock
        self.bus = bus or EventBus("edgedesk:" + store.source)
        self.session = uuid4().hex
        self.quit = Event()
        self.threads = []
        self.lock = Lock()
        self.latest = {}
        self.ignored = 0
        self.note = "Waiting for market data"
        self.after = None
        self.audit = dict(ok=None, revision=0, decisions=0, postings=0, errors=[], at=None)
        self.next_check = 0
        self.shared_quotes = False
        self.direct = self.source == "kite" and bool(
            os.getenv("EDGE_KITE_API_KEY") and os.getenv("EDGE_KITE_ACCESS_TOKEN"))
        self.tape = DemoTape() if self.source == "demo" else None

    def set_status(self, message):
        with self.lock:
            self.note = message

    def publish(self, item):
        """One monotone timeline per stock. Same-time updates need a distinct key."""
        symbol = item["symbol"]
        with self.lock:
            old = self.latest.get(symbol)
            if old and old["at"] > item["at"]:
                self.ignored += 1
                return False
            if not self.bus.publish(item):
                return False
            self.latest[symbol] = item
            return True

    def market(self, rows):
        """Forward only this profile's source. Never treat receipt time as exchange time."""
        feed = {"kite":POLL, "public":PUBLIC, "monetry":ANGEL}.get(self.source)
        if (self.direct and not self.shared_quotes) or not feed:
            return
        received = self.clock()
        for symbol, row in rows.items():
            if symbol not in SYMS:
                continue
            try:
                source_at = datetime.fromisoformat(row["stamp"])
                item = event(feed, symbol, paise(row["price"]), source_at, received)
                if self.publish(item):
                    self.set_status(feed + (" · delayed" if item["delayed"] else " · receiving quotes"))
            except (KeyError, TypeError, ValueError, ArithmeticError, OverflowError):
                with self.lock:
                    self.ignored += 1

    def _poll_snapshot(self, terminal, last):
        """Copy public fields only. Monetry updates its tick dictionary in place."""
        field = {"kite": "quotes", "public": "board", "monetry": "ticks"}[self.source]
        with terminal.LOCK:
            if self.shared_quotes and terminal.STATE.get("source") != self.source:
                return last
            values = terminal.STATE.get(field) or {}
            rows = {s: {"price": values[s].get("price"), "stamp": values[s].get("stamp")}
                    for s in SYMS if isinstance(values.get(s), dict)}
        if not rows:
            self.set_status("Waiting for a quote snapshot")
        changed = {s: row for s, row in rows.items() if (last or {}).get(s) != row}
        if changed:
            self.market(changed)
        return rows

    def _markets(self):
        if self.direct and not self.shared_quotes:
            kite_loop(self.quit, self.publish, self.set_status)
            return
        if self.source == "monetry" and not self.shared_quotes:
            return  # Existing Monetry SSE reader calls market() for each batch.
        from edgedesk.web import terminal
        last = None
        while not self.quit.is_set():
            if self.tape:
                for item in self.tape.step(self.clock()):
                    self.publish(item)
                self.set_status("Simulated tape · independent of paper fills")
            else:
                last = self._poll_snapshot(terminal, last)
            self.quit.wait(1 if self.tape else .5)

    def decisions(self):
        for item in self.store.stream_updates(self.after):
            self.bus.publish(item)
            self.after = item["revision"]
        self.after = self.after or 0
        # Check immediately on startup, then after changes and at least once per minute.
        t = monotonic()
        if t >= self.next_check or (self.after != self.audit["revision"] and t >= self.next_check-57):
            result = self.store.reconcile()
            self.audit = dict(result, at=stamp(self.clock()))
            self.next_check = t + 60

    def _accounts(self):
        while not self.quit.is_set():
            try:
                self.decisions()
            except Exception as exc:
                self.audit = dict(ok=False, revision=self.after or 0, decisions=0, postings=0,
                                  errors=["Account check unavailable"], at=stamp(self.clock()))
                log.warning("Stream account check deferred (%s)", type(exc).__name__)
                self.quit.wait(4)
            self.quit.wait(.5)

    def _redis(self):
        while not self.quit.is_set():
            self.bus.pump()
            self.quit.wait(.2)

    def start(self, enable_feeds=True):
        tasks = [self._accounts]
        if self.bus.status()["mode"] == "redis":
            tasks.append(self._redis)
        if self.tape or (enable_feeds and (self.source != "monetry" or self.shared_quotes)):
            tasks.append(self._markets)
        for task in tasks:
            thread = Thread(target=task, name="edge-"+task.__name__, daemon=True)
            self.threads.append(thread)
            thread.start()

    def close(self):
        self.quit.set()
        for thread in self.threads:
            thread.join(timeout=4)
        self.bus.close()

    def frame(self, cursor=0, session=None):
        at = self.clock()
        reset = session is not None and session != self.session
        with self.lock:
            batch = self.bus.read(0 if reset else cursor)
            rows = []
            for symbol in SYMS:
                item = self.latest.get(symbol)
                if item:
                    age = (at - datetime.fromisoformat(item["at"])).total_seconds()
                    rows.append(dict(item, stale=age > TTL[item["feed"]]))
            note, ignored = self.note, self.ignored
        if reset:
            batch["gap"] = True
        return dict(batch, session=self.session, at=stamp(at), source=self.source, quotes=rows,
                    bus=self.bus.status(), feed_status=note, ignored=ignored, reconciliation=self.audit)
