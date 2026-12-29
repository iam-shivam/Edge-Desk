"""Append-only exchange facts and read-only projections for one SQL account.

The caller owns the account row lock. Each accepted change of ownership is
committed with the order, receipt, postings and outbox. Synthetic prints have
their own sequence and do not advance the financial revision.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from time import perf_counter

from sqlalchemy import BigInteger, JSON, String, column, func, select, table

from edgedesk.trading import impact, oms_core, routing
from edgedesk.trading.matching import OrderBook

INTERVAL = 30
ORIGIN = "0" * 64


def _stream(name, *fields):
    # Lightweight SQL expressions, as in the financial outbox. Legacy paper
    # books can open and replay their orders before the 0017 schema exists.
    return table("edge_depth_" + name, column("account", String), column("symbol", String),
                 column("seq", BigInteger), *fields)


class HistoryError(RuntimeError):
    """Inconsistent durable history. Never silently seed over existing data."""


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def active(account, symbol):
    keys = ("id", "priority", "side", "price", "qty", "filled")
    return [{k: o[k] for k in keys} for o in oms_core.resting(account, symbol)]


def book_for(state):
    return OrderBook.restore(state["market"], state["orders"])


def initial(account, symbol, step=0, sequence=0):
    mark = account["quotes"][routing.instrument(symbol)]["price"]
    if symbol.startswith("@"):
        book = routing.ladder(mark, symbol[1], step, sequence)
        return dict(market=book.external(), orders=[], step=step, tape=[])
    old = account.get("depth", {}).get(symbol)
    orders = active(account, symbol)
    if old and old["anchor"] == mark and not sequence:
        market = old
    else:
        priority = max(sequence, old["sequence"] if old else 0)
        book = OrderBook.restore(dict(anchor=mark, sequence=priority, lots=[]), orders)
        book.replenish(step)
        market = book.external()
    return dict(market=market, orders=orders, step=step, tape=[])


def changes(before, market, orders, step, trades, side, order_id=None):
    # Persist only changed maker lots, not a full ladder per simulated tick.
    prior = {lot[0]: lot for lot in before.get("market", {}).get("lots", [])}
    current = {lot[0]: lot for lot in market["lots"]}
    body = dict(version=1, step=step, anchor=market["anchor"], priority=market["sequence"],
                remove=sorted(prior.keys() - current.keys()),
                put=[v for k,v in current.items() if prior.get(k) != v],
                prints=[dict(price=t["price"], qty=t["qty"], side=side, order_id=t["order_id"])
                        for t in trades], order_id=order_id)
    if before.get("orders") != orders:
        body["orders"] = orders
    return body


def reduce_event(before, event):
    """A pure reducer. No current clock, background worker or order submission."""
    body = event["body"]
    if body.get("version") != 1:
        raise HistoryError("Unknown exchange event version.")
    old = before.get("market", {})
    lots = {lot[0]:lot for lot in old.get("lots", [])}
    for key in body["remove"]:
        del lots[key]
    for lot in body["put"]:
        lots[lot[0]] = lot
    market = dict(anchor=body["anchor"], sequence=body["priority"],
                  lots=[lots[k] for k in sorted(lots)])
    tape = [dict(t, at=event["at"]) for t in reversed(body["prints"])]
    if old.get("anchor") == market["anchor"]:
        tape.extend(before["tape"])
    result = dict(market=market, orders=body.get("orders", before.get("orders", [])),
                  step=body["step"], tape=tape[:16])
    # Never add defaults to legacy projections. Their exact hashes are durable.
    if "impact" in body:
        result["impact"] = body["impact"]
    return result


@dataclass(frozen=True)
class Cursor:
    seq: int
    digest: str
    state: dict


def public_frame(state, event):
    book = book_for(state)
    return dict(seq=event["seq"], at=event["at"], kind=event["kind"], revision=event["revision"],
                anchor=book.anchor, bids=book.depth("BUY"), asks=book.depth("SELL"),
                orders=state["orders"], tape=state["tape"], prints=event["body"]["prints"],
                order_id=event["body"]["order_id"], impact=state.get("impact", {}))


def check_event(event):
    if digest({k:v for k,v in event.items() if k != "digest"}) != event["digest"]:
        raise HistoryError(f"Exchange event {event['seq']} failed its integrity check.")


class ExchangeJournal:
    heads = _stream("heads", column("digest", String))
    events = _stream("events", column("revision", BigInteger), column("kind", String),
                     column("at", String), column("body", JSON), column("previous", String),
                     column("result", String), column("digest", String))
    snapshots = _stream("snapshots", column("at", String), column("state", JSON))

    def __init__(self, source):
        self.source = source
        self.cache = {}

    def scope(self, table, symbol):
        return (table.c.account == self.source) & (table.c.symbol == symbol)

    def head(self, db, symbol):
        row = db.execute(select(self.heads).where(self.scope(self.heads, symbol))).mappings().first()
        if not row:
            if db.scalar(select(self.events.c.seq).where(self.scope(self.events, symbol)).limit(1)):
                raise HistoryError("Exchange stream has no committed head.")
            return 0, ORIGIN
        return row["seq"], row["digest"]

    def _checkpoint(self, db, symbol, target, warnings):
        s, e = self.snapshots, self.events
        q = select(s).where(self.scope(s, symbol), s.c.seq <= target).order_by(s.c.seq.desc())
        for snap in db.execute(q).mappings():
            seq = snap["seq"]
            ev = db.execute(select(e).where(self.scope(e, symbol), e.c.seq == seq)).mappings().first()
            if not ev:
                raise HistoryError(f"Missing exchange event {seq}.")
            check_event(ev)
            if digest(snap["state"]) == ev["result"]:
                return Cursor(seq, ev["digest"], snap["state"])
            warnings.append(f"Ignored invalid snapshot at {seq}.")
        return Cursor(0, ORIGIN, {})

    def replay(self, db, symbol, target=None, *, audit=False, count=1):
        """Replay through an exact sequence. A full audit bypasses every snapshot."""
        start = perf_counter()
        head, fingerprint = self.head(db, symbol)
        if target is None:
            target = head
        if target < 0 or target > head or (target == 0 and head):
            raise ValueError("Choose a recorded exchange sequence.")
        events, snaps = self.events, self.snapshots
        where = self.scope(events, symbol)
        warnings, frames = [], []
        if audit:
            cursor = Cursor(0, ORIGIN, {})
        else:
            cursor = self._checkpoint(db, symbol, target, warnings)
        checkpoint = cursor.seq
        end = min(head, target + count - 1)
        if checkpoint == target and target:
            ev = db.execute(select(events).where(where, events.c.seq == target)).mappings().one()
            frames.append(public_frame(cursor.state, ev))
        q = (select(events).where(where, events.c.seq > checkpoint, events.c.seq <= end)
             .order_by(events.c.seq).execution_options(yield_per=128))
        with db.execute(q) as rows:
            for event in rows.mappings():
                seq = event["seq"]
                if seq != cursor.seq + 1 or event["previous"] != cursor.digest:
                    raise HistoryError(f"Sequence or chain gap before event {seq}.")
                check_event(event)
                try:
                    state = reduce_event(cursor.state, event)
                except (KeyError, ValueError, TypeError, IndexError) as exc:
                    raise HistoryError(f"Invalid exchange delta at event {seq}.") from exc
                if digest(state) != event["result"]:
                    raise HistoryError(f"State mismatch after event {seq}.")
                cursor = Cursor(seq, event["digest"], state)
                if seq >= target:
                    frames.append(public_frame(state, event))
        if cursor.seq != end or (end == head and cursor.digest != fingerprint):
            raise HistoryError("Exchange history does not reach its committed sequence.")
        if audit:
            keys = ((snaps.c.account == events.c.account) & (snaps.c.symbol == events.c.symbol)
                    & (snaps.c.seq == events.c.seq))
            query = select(snaps.c.seq, snaps.c.state, events.c.result).select_from(
                snaps.join(events, keys)).where(self.scope(snaps, symbol))
            for seq, state, result in db.execute(query):
                if digest(state) != result:
                    warnings.append(f"Invalid snapshot at {seq}.")
        duration = (perf_counter()-start)*1000
        stats = dict(through=end, checkpoint=checkpoint, replayed=end-checkpoint,
                     elapsed_ms=round(duration, 3), warnings=warnings,
                     events_per_second=round(1000*(end-checkpoint)/duration) if duration and end>checkpoint else None)
        return cursor, frames, stats

    def recover(self, db, account, symbol):
        head, _ = self.head(db, symbol)
        e = self.events
        size, high = db.execute(select(func.count(), func.max(e.c.seq)).where(
            self.scope(e, symbol))).one()
        if size != head or (high or 0) != head:
            raise HistoryError("Missing or unexpected exchange sequence. Inspect the journal.")
        current, _, stats = self.replay(db, symbol)
        if head:
            self.check_account(current, account, symbol)
            self.cache[symbol] = current
        return stats

    @staticmethod
    def check_account(current, account, symbol):
        if (current.state["orders"] != active(account, symbol)
                or current.state["market"]["anchor"] != account["quotes"][routing.instrument(symbol)]["price"]):
            raise HistoryError("Recovered queue differs from the paper orders or mark.")

    def current(self, db, symbol, account):
        seq, fingerprint = self.head(db, symbol)
        if not seq:
            if symbol.startswith("@") and symbol in account.get("depth", {}):
                raise HistoryError("Missing venue history for recorded executions.")
            return Cursor(0, ORIGIN, initial(account, symbol))
        cached = self.cache.get(symbol)
        # Even if a SQL commit failed, an uncommitted cursor can never be used.
        if not cached or (cached.seq, cached.digest) != (seq, fingerprint):
            self.recover(db, account, symbol)
            cached = self.cache[symbol]
        self.check_account(cached, account, symbol)
        return cached

    def append(self, db, symbol, cursor, *, kind, at, revision, market, orders,
               step, trades=(), side=None, order_id=None, cancelled=(), response=None):
        seq = cursor.seq + 1
        before = cursor.state if cursor.seq else {}
        body = changes(before, market, orders, step, trades, side, order_id)
        if symbol.startswith("@"):
            if response is None:
                response = before.get("impact", {}) if kind != "TICK" else {}
                if kind == "ORDER":
                    response = impact.pending(response, side, sum(t["qty"] for t in trades))
            body["impact"] = response
        if cancelled:
            body["cancelled"] = cancelled
        event = dict(account=self.source, symbol=symbol, seq=seq, at=at, revision=revision,
                     previous=cursor.digest, kind=kind, body=body)
        state = reduce_event(before, event)
        event["result"] = digest(state)
        event["digest"] = digest(event)
        db.execute(self.events.insert().values(**event))
        if seq == 1 or seq % INTERVAL == 0:
            db.execute(self.snapshots.insert().values(account=self.source, symbol=symbol,
                                                        seq=seq, at=at, state=state))
        if cursor.seq:
            update = self.heads.update().where(self.scope(self.heads, symbol),
                self.heads.c.seq == cursor.seq, self.heads.c.digest == cursor.digest)
            changed = db.execute(update.values(seq=seq, digest=event["digest"]))
            if changed.rowcount != 1:
                raise HistoryError("Concurrent exchange update. Retry the original intent.")
        else:
            db.execute(self.heads.insert().values(account=self.source, symbol=symbol,
                                                   seq=seq, digest=event["digest"]))
        result = Cursor(seq, event["digest"], state)
        self.cache[symbol] = result
        return result

    def record_account(self, db, before, after, revision, at, cmd, receipt, accepted):
        """Called inside the PaperStore commit, including legacy cancel and halt."""
        action = cmd["action"]
        lane = cmd.get("symbol")
        if cmd.get("venue_id") and action in ("route","exchange"):
            lane = routing.stream(lane, cmd["venue_id"])
        mode = action == "route" and cmd.get("op") == "mode" and accepted
        symbols = {o["symbol"] for o in before["orders"]
                   if o.get("venue") == "depth" and o["status"] in oms_core.PENDING}
        if action == "exchange" or mode:
            symbols.add(lane)
        if accepted and action == "tick":
            keys = [lane]
            if len(lane) <= 27:
                keys.extend(routing.stream(lane, v) for v in routing.VENUES)
            symbols.update(db.scalars(select(self.heads.c.symbol).where(
                self.heads.c.account == self.source, self.heads.c.symbol.in_(keys))))
        for symbol in sorted(symbols):
            is_trade = action == "exchange" and symbol == lane
            reset = accepted and action == "tick" and routing.instrument(symbol) == lane
            changed_mode = mode and symbol == lane
            orders = active(after, symbol)
            if not is_trade and not reset and not changed_mode and orders == active(before, symbol):
                continue
            current = self.current(db, symbol, before)
            market = current.state["market"]
            step = current.state["step"]
            kind, prints = action.upper(), []
            if changed_mode:
                kind = cmd["mode"]
            if is_trade:
                if accepted:
                    kind = "MATCH" if cmd.get("flow") else "REPLACE" if cmd.get("replace_id") else "ORDER"
                    prints = receipt["trades"]
                    market = after["depth"][symbol]
                    step = cmd.get("step", step)
                else:
                    kind = "REJECT"
            if reset and market["anchor"] != after["quotes"][lane]["price"]:
                market = initial(after, symbol, step, market["sequence"])["market"]
            cancelled = [o["id"] for o in after["orders"] if o.get("venue") == "depth"
                         and o["symbol"] == routing.instrument(symbol)
                         and o.get("venue_id") == (symbol[1] if symbol.startswith("@") else None)
                         and o["status"] == "CANCELLED"
                         and (o["id"] > len(before["orders"])
                              or before["orders"][o["id"] - 1]["status"] in oms_core.PENDING)]
            self.append(db, symbol, current, kind=kind, revision=revision, at=at, market=market,
                        orders=orders, step=step, trades=prints, side=cmd.get("side"),
                        order_id=receipt.get("order_id"), cancelled=cancelled)
