"""One simulated venue per paper workspace. No provider or broker IO.

The matching lane serializes simulated and HTTP arrivals. Only decisions that
touch the account go to SQL. Store the pre-match external queue with each such
decision so replay needs neither a live feed nor the original simulator clock.
"""
from collections import Counter
from logging import getLogger
from threading import Event, Lock, Thread
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from edgedesk.trading import oms_core
from edgedesk.trading.matching import OrderBook
from edgedesk.trading.paper_store import transaction

log = getLogger("uvicorn.error")


def delta(previous, current):
    """Replace changed non-book fields and upsert levels. Zero deletes a price."""
    if (not previous or previous["session"] != current["session"]
            or previous["symbol"] != current["symbol"]
            or previous["sequence"] + 1 != current["sequence"]):
        return current
    fields = {key: value for key, value in current.items()
              if key not in ("bids", "asks") and previous.get(key) != value}
    for side in ("bids", "asks"):
        old = {row["price"]:row for row in previous[side]}
        changes = [row for row in current[side] if old.pop(row["price"], None) != row]
        fields[side] = changes + [dict(price=price, qty=0) for price in old]
    return dict(fields, type="delta", session=current["session"], symbol=current["symbol"],
                previous=previous["sequence"])


class Exchange:
    def __init__(self, store):
        self.store = store
        self.session = uuid4().hex
        self.lock = Lock()
        self.markets = {}
        self.frames = {}
        self.subscribers = Counter()
        self.working = set()
        self.stop = Event()
        self.worker = None
        self.step = 0
        self.projection = None
        self.projection_key = None

    def start(self):
        if self.store.scanner:
            return
        with transaction(self.store.engine, False) as db:
            row = self.store._row(db, False)
            for symbol in row["snapshot"]["quotes"]:
                if oms_core.resting(row["snapshot"], symbol):
                    self.working.add(symbol)
        self.worker = Thread(target=self._run, name="paper-depth", daemon=True)
        self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join()

    def _run(self):
        while not self.stop.wait(1):
            try:
                self.advance()
            except (SQLAlchemyError, ValueError):
                log.warning("Market depth update deferred. Retrying on the next cycle.")

    def _book(self, state, symbol):
        orders = oms_core.resting(state, symbol)
        market = self.markets.get(symbol) or state.get("depth", {}).get(symbol)
        anchor = state["quotes"][symbol]["price"]
        if market and market["anchor"] == anchor:
            return OrderBook.restore(market, orders)
        # A manual demo tick moves the reference. Resting orders keep priority.
        book = OrderBook.restore(dict(anchor=anchor, sequence=market["sequence"] if market else 0,
                                      lots=[]), orders)
        book.replenish(self.step)
        return book

    def _publish(self, row, symbol, book, trades=(), aggressor=None):
        state = row["snapshot"]
        now = self.store.clock().isoformat()
        # Simulated-only trades never change the ledger. Avoid copying its
        # history for each subscribed instrument on every clock tick.
        account = dict(state)
        oms_core.roll_day(account, now)
        key = (row["revision"], account["day"])
        if key != self.projection_key:
            self.projection = oms_core.view(account)
            self.projection_key = key
        view = self.projection
        orders = [o for o in view["orders"] if o["symbol"] == symbol and o.get("venue") == "depth"]
        active = [o for o in orders if o["status"] in oms_core.PENDING]
        recent = [o for o in orders if o["status"] not in oms_core.PENDING][:8]
        if active:
            self.working.add(symbol)
        else:
            self.working.discard(symbol)
        pos = next((p for p in view["positions"] if p["symbol"] == symbol), {})
        prev = self.frames.get(symbol, {})
        sequence = prev.get("sequence", 0) + 1
        tape = [dict(price=trade["price"], qty=trade["qty"], side=aggressor,
                     at=now, order_id=trade["order_id"]) for trade in reversed(trades)]
        if prev.get("anchor") == book.anchor:
            tape += prev["tape"]
        frame = dict(type="snapshot", session=self.session, symbol=symbol, sequence=sequence,
                     simulated=True, at=now, revision=row["revision"], anchor=book.anchor,
                     bids=book.depth("BUY"), asks=book.depth("SELL"), tape=tape[:16],
                     active=active, recent=recent, shares=pos.get("available", 0),
                     available=view["summary"]["available"], reserved=view["summary"]["reserved"],
                     halted=view["halted"], loss_locked=view["summary"]["loss_locked"],
                     max_order=view["limits"]["max_order"])
        self.markets[symbol] = book.external()
        # Publish immutable frames atomically. Socket readers do not touch SQL.
        self.frames[symbol] = frame
        return frame

    def snapshot(self, symbol):
        with self.lock, transaction(self.store.engine, False) as db:
            row = self.store._row(db, False)
            prev = self.frames.get(symbol)
            if (prev and prev["revision"] == row["revision"]
                    and prev["at"][:10] == self.store.clock().isoformat()[:10]):
                return prev
            return self._publish(row, symbol, self._book(row["snapshot"], symbol))

    def watch(self, symbol, change):
        with self.lock:
            self.subscribers[symbol] += change

    def _commit(self, key, cmd, market):
        """Publish only after the account, postings and outbox commit together."""
        symbol = cmd["symbol"]
        with transaction(self.store.engine) as db:
            result = self.store.submit_in(db, key, cmd, market=market)
            row = self.store._row(db, False)
        fresh = result["accepted"] and not result["replayed"]
        if fresh:
            self.markets[symbol] = row["snapshot"]["depth"][symbol]
        book = self._book(row["snapshot"], symbol)
        receipt = result["receipt"]
        frame = self._publish(row, symbol, book, receipt["trades"] if fresh else (), cmd["side"])
        return dict(frame=frame, receipt=receipt, accepted=result["accepted"], replayed=result["replayed"])

    def submit(self, key, cmd):
        with self.lock:
            with transaction(self.store.engine, False) as db:
                state = self.store._row(db, False)["snapshot"]
            market = self._book(state, cmd["symbol"]).external()
            return self._commit("intent:" + key, dict(cmd, action="exchange"), market)

    def advance(self):
        """One shared simulation step per watched or working instrument."""
        with self.lock:
            symbols = self.working | {s for s, count in self.subscribers.items() if count > 0}
            if not symbols:
                return
            self.step += 1
            for symbol in sorted(symbols):
                with transaction(self.store.engine, False) as db:
                    row = self.store._row(db, False)
                book = self._book(row["snapshot"], symbol)
                book.replenish(self.step)
                side = "BUY" if self.step % 2 else "SELL"
                qty = 1 + self.step * 7 % 12
                before = book.external()
                _, _, trades = book.submit(side, qty)
                if any(trade["order_id"] for trade in trades):
                    # Re-check the locked projection. A simultaneous cancellation,
                    # halt or limits change can remove a resting order.
                    cmd = dict(action="exchange", symbol=symbol, side=side, qty=qty, flow=True)
                    self._commit("flow:" + uuid4().hex, cmd, before)
                else:
                    self._publish(row, symbol, book, trades, side)
