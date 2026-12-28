"""Single-book execution and multi-venue simulation per workspace. No broker IO.

The matching lane serializes both simulated and HTTP arrivals. Financial
revisions and durable exchange sequences advance independently. WebSocket
sequence numbers remain connection-session specific.
"""
from collections import Counter
from logging import getLogger
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from edgedesk.trading import oms_core, schedule_worker
from edgedesk.trading.exchange_journal import book_for, HistoryError
from edgedesk.trading.paper_store import transaction
from edgedesk.trading.venue_hub import VenueHub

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
        self.hub = VenueHub(self)
        self.recovered = {}
        self.blocked = {}
        self.frames = {}
        self.subscribers = Counter()
        self.working = set()
        self.stop = Event()
        self.worker = None
        self.projection = None
        self.projection_key = None

    def start(self):
        if self.store.scanner:
            return
        with transaction(self.store.engine) as db:
            row = self.store._row(db, True)
            self.hub.restore(db, row)
            for symbol in row["snapshot"]["quotes"]:
                try:
                    self.recovered[symbol] = self.store.depth.recover(db, row["snapshot"], symbol)
                except HistoryError as exc:
                    self.blocked[symbol] = str(exc)
                    log.error("Exchange recovery blocked for %s", symbol)
                    continue
                if oms_core.resting(row["snapshot"], symbol) or schedule_worker.running(row, symbol):
                    self.working.add(symbol)
        self.worker = Thread(target=self._run, name="paper-depth", daemon=True)
        self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join()

    def _run(self):
        next_quote = monotonic()+1
        while not self.stop.wait(.05):
            try:
                refresh = monotonic() >= next_quote
                if refresh:
                    next_quote = monotonic()+1
                    self.advance()
                if refresh or self.hub.working:
                    self.hub.pump(refresh)
            except (SQLAlchemyError, ValueError):
                log.warning("Market depth update deferred. Retrying on the next cycle.")

    def _current(self, db, row, symbol):
        if symbol in self.blocked:
            raise HistoryError(self.blocked[symbol])
        return self.store.depth.current(db, symbol, row["snapshot"])

    def _publish(self, row, symbol, cursor):
        book = book_for(cursor.state)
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
        if active or schedule_worker.running(row, symbol):
            self.working.add(symbol)
        else:
            self.working.discard(symbol)
        pos = next((p for p in view["positions"] if p["symbol"] == symbol), {})
        prev = self.frames.get(symbol, {})
        sequence = prev.get("sequence", 0) + 1
        frame = dict(type="snapshot", session=self.session, symbol=symbol, sequence=sequence,
                     simulated=True, at=now, revision=row["revision"], anchor=book.anchor,
                     bids=book.depth("BUY"), asks=book.depth("SELL"), tape=cursor.state["tape"],
                     cursor=cursor.seq,
                     active=active, recent=recent, shares=pos.get("available", 0),
                     available=view["summary"]["available"], reserved=view["summary"]["reserved"],
                     halted=view["halted"], loss_locked=view["summary"]["loss_locked"],
                     max_order=view["limits"]["max_order"])
        # Publish immutable frames atomically. Socket readers do not touch SQL.
        self.frames[symbol] = frame
        return frame

    def snapshot(self, symbol):
        with self.lock, transaction(self.store.engine) as db:
            row = self.store._row(db, True)
            cursor = self._current(db, row, symbol)
            prev = self.frames.get(symbol)
            if (prev and prev["revision"] == row["revision"]
                    and prev["cursor"] == cursor.seq
                    and prev["at"][:10] == self.store.clock().isoformat()[:10]):
                return prev
            return self._publish(row, symbol, cursor)

    def watch(self, symbol, change):
        with self.lock:
            self.subscribers[symbol] += change

    def submit(self, key, cmd):
        """Serialize market observation, decision and durable event on the account lock."""
        symbol = cmd["symbol"]
        with self.lock:
            with transaction(self.store.engine) as db:
                current = self._current(db, self.store._row(db, True), symbol)
                result = self.store.submit_in(db, "intent:" + key, dict(cmd, action="exchange"),
                                              market=current.state["market"])
                row = self.store._row(db, False)
                cursor = self._current(db, row, symbol)
            frame = self._publish(row, symbol, cursor)
            return dict(frame=frame, receipt=result["receipt"], accepted=result["accepted"],
                        replayed=result["replayed"])

    def schedule(self, key, cmd):
        """Freeze server observations and start or change a parent under the account lock."""
        with self.lock:
            with transaction(self.store.engine) as db:
                row = self.store._row(db, True)
                if cmd["op"] == "start":
                    symbol = cmd["symbol"]
                else:
                    idx = cmd["parent_id"] - 1
                    orders = row["snapshot"]["orders"]
                    if idx < 0 or idx >= len(orders) or orders[idx].get("venue") != "algo":
                        raise ValueError("Unknown parent order.")
                    symbol = orders[idx]["symbol"]
                extra = {}
                if cmd["op"] in ("start", "resume"):
                    cursor = self._current(db, row, symbol)
                    extra["seq"] = cursor.seq
                    if cmd["op"] == "start":
                        weights, label = schedule_worker.profile(db, self.store.depth, symbol, cmd["slots"])
                        extra.update(weights=weights, profile=label, market=cursor.state["market"])
                result = self.store.submit_in(db, "intent:" + key, dict(cmd, action="algo"),
                                              observed=extra)
                row = self.store._row(db, False)
            if schedule_worker.running(row, symbol):
                self.working.add(symbol)
            elif not oms_core.resting(row["snapshot"], symbol):
                self.working.discard(symbol)
            return {k:result[k] for k in ("receipt", "accepted", "replayed")}

    def advance(self):
        """One shared simulation step per watched or working instrument."""
        with self.lock:
            symbols = self.working | {s for s, count in self.subscribers.items() if count > 0}
            if not symbols:
                return
            for symbol in sorted(symbols - self.blocked.keys()):
                try:
                    self._advance_one(symbol)
                except HistoryError as exc:
                    self.blocked[symbol] = str(exc)
                    log.error("Stopped matching on inconsistent %s history", symbol)

    def _advance_one(self, symbol):
        with transaction(self.store.engine) as db:
            row = self.store._row(db, True)
            current = self._current(db, row, symbol)
            book = book_for(current.state)
            step = current.state["step"] + 1
            book.replenish(step)
            side = "BUY" if step % 2 else "SELL"
            qty = 1 + step * 7 % 12
            before = book.external()
            _, _, trades = book.submit(side, qty)
            if any(t["order_id"] for t in trades):
                cmd = dict(action="exchange", symbol=symbol, side=side, qty=qty, flow=True, step=step)
                self.store.submit_in(db, "flow:" + uuid4().hex, cmd, market=before)
                row = self.store._row(db, False)
                cursor = self._current(db, row, symbol)
            else:
                cursor = self.store.depth.append(db, symbol, current, kind="FLOW",
                    revision=row["revision"], at=self.store.clock().isoformat(), market=book.external(),
                    orders=current.state["orders"], step=step, trades=trades, side=side)
            if schedule_worker.running(row, symbol):
                row, cursor = schedule_worker.dispatch(self.store, db, row, symbol, cursor)
        self._publish(row, symbol, cursor)
