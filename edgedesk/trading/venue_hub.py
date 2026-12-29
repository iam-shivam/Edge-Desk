"""Paper multi-venue service. All decisions use the existing SQL account lock."""
from collections import Counter
from datetime import datetime
import logging

from sqlalchemy import select

from edgedesk.trading import impact, oms_core, routing, slicing
from edgedesk.trading.exchange_journal import HistoryError, check_event
from edgedesk.trading.paper_store import transaction

log = logging.getLogger("uvicorn.error")


class VenueHub:
    def __init__(self, exchange):
        self.exchange = exchange
        self.store = exchange.store
        self.lock = exchange.lock
        self.working = set()
        self.next_due = {}
        self.subscribers = Counter()
        self.frames = {}
        self.blocked = {}

    def restore(self, db, row):
        journal = self.store.depth
        heads = journal.heads.c
        for key in db.scalars(select(heads.symbol).where(
                heads.account == self.store.source, heads.symbol.like("@%"))):
            try:
                journal.recover(db, row["snapshot"], key)
            except HistoryError as exc:
                self.blocked[routing.instrument(key)] = str(exc)
        self.working.update(p["symbol"] for p in row["snapshot"]["orders"] if routing.needs_work(p))

    def watch(self, symbol, change):
        with self.lock:
            self.subscribers[symbol] += change

    def _books(self, db, row, symbol):
        if symbol in self.blocked:
            raise HistoryError(self.blocked[symbol])
        journal = self.store.depth
        modes = row["snapshot"].get("venue_modes", {})
        now = self.store.clock().isoformat()
        result = []
        for name in routing.VENUES:
            key = routing.stream(symbol, name)
            current = journal.current(db, key, row["snapshot"])
            stamp = now
            if current.seq:
                event = journal.events
                stamp = db.scalar(select(event.c.at).where(journal.scope(event, key),
                                                            event.c.seq == current.seq))
                if not stamp:
                    raise HistoryError("Venue quote has no committed time.")
            venue = routing.quote(name, current.state["market"], current.seq,
                                  modes.get(key,"OPEN"), stamp, now)
            venue.update(impact=current.state.get("impact", {}), liquidity=impact.metrics(venue))
            result.append(venue)
        return result

    def _frame(self, db, row, symbol):
        venues = self._books(db,row,symbol)
        view = oms_core.view(row["snapshot"])
        routes = [p for p in view["orders"] if p.get("venue") == "route" and p["symbol"] == symbol]
        shares = next((p["available"] for p in view["positions"] if p["symbol"] == symbol), 0)
        book = routing.consolidated(venues)
        return dict(symbol=symbol, venues=venues, book=book, liquidity=impact.metrics(book),
                    routes=[p for i,p in enumerate(routes) if i < 20 or routing.needs_work(p)],
                    anchor=view["quotes"][symbol]["price"], revision=row["revision"],
                    available=view["summary"]["available"], max_order=view["limits"]["max_order"],
                    shares=shares, halted=view["halted"], at=self.store.clock().isoformat(),
                    simulated=True, session=self.exchange.session,
                    sequence=self.frames.get(symbol,{}).get("sequence",0)+1)

    def _publish(self, frame):
        symbol = frame["symbol"]
        self.frames[symbol] = frame
        if any(map(routing.needs_work, frame["routes"])):
            self.working.add(symbol)
            due = [leg["due"] if leg["state"] == "PENDING" else leg["confirm_at"]
                   for p in frame["routes"] for leg in p["legs"]
                   if leg["state"] in ("PENDING","UNCONFIRMED")]
            self.next_due[symbol] = min(map(datetime.fromisoformat,due)) if due else self.store.clock()
        else:
            self.working.discard(symbol)
            self.next_due.pop(symbol, None)

    def snapshot(self, symbol):
        with self.lock:
            with transaction(self.store.engine) as db:
                frame = self._frame(db, self.store._row(db, True), symbol)
            self._publish(frame)
            return frame

    def submit(self, cmd, key=None):
        """No caller-supplied quotes or allocation. A preview never writes an intent."""
        symbol = cmd["symbol"]
        with self.lock:
            with transaction(self.store.engine) as db:
                row = self.store._row(db, True)
                observed = {}
                if cmd["op"] == "start":
                    observed["decision"] = routing.plan(cmd, self._books(db, row, symbol))
                result = self.store.submit_in(db, "intent:"+key if key else "route-preview",
                                              dict(cmd, action="route"), observed=observed,
                                              preview=key is None)
                if key is None:
                    return dict(observed["decision"], accepted=result["accepted"],
                                estimate=impact.estimate(observed["decision"], cmd["side"]),
                                message=result["receipt"]["message"], simulated=True)
                frame = self._frame(db, self.store._row(db, False), symbol)
            self._publish(frame)
            return dict(frame=frame, **{k:result[k] for k in ("accepted","replayed","receipt")})

    def _refresh(self, db, row, symbol):
        journal = self.store.depth
        snapshot = row["snapshot"]
        active = {}
        net = 0
        for name in routing.VENUES:
            key = routing.stream(symbol, name)
            if snapshot.get("venue_modes",{}).get(key) in ("STALE","OFFLINE"):
                continue
            current = journal.current(db, key, snapshot)
            state = current.state.get("impact", {})
            net += state.get("BUY", 0) - state.get("SELL", 0)
            active[name] = (key, current, state)
        for name, (key, current, state) in active.items():
            step = current.state["step"]+1
            market = current.state["market"]
            book = routing.ladder(market["anchor"], name, step, market["sequence"])
            response = impact.evolve(state, net)
            book = impact.reshape(book, response, routing.VENUES[name]["tick"])
            side = "BUY" if (step+ord(name)) % 2 else "SELL"
            _, _, prints = book.submit(side, 1+step%2)
            journal.append(db, key, current, kind="FLOW", at=self.store.clock().isoformat(),
                           revision=row["revision"], market=book.external(), orders=[], step=step,
                           trades=prints, side=side, response=response)

    def _update(self, db, parent, op, suffix, **extra):
        result = self.store.submit_in(db, f"route:{parent['id']}:{suffix}",
            dict(action="route", op=op, parent_id=parent["id"], symbol=parent["symbol"], **extra))
        if not result["accepted"]:
            raise ValueError(result["receipt"]["message"])
        return self.store._row(db, False)

    def _confirm(self, db, row, p, leg):
        # Recover the committed receipt AND venue prints, never resubmit a missing ACK.
        event = self.store.events
        intent = f"route:{p['id']}:leg:{leg['slot']}"
        ev = db.execute(select(event).where(event.c.account == self.store.source,
                                            event.c.intent == intent)).mappings().first()
        journal = self.store.depth
        key = routing.stream(p["symbol"], leg["venue"])
        e = journal.events
        if not ev or not ev["accepted"] or ev["receipt"]["order_id"] != leg["order_id"]:
            raise HistoryError("Missing committed child receipt. Routing suspended.")
        trade = db.execute(select(e).where(journal.scope(e,key), e.c.revision == ev["revision"],
                                           e.c.kind == "ORDER")).mappings().first()
        if not trade:
            raise HistoryError("Missing venue record. Routing suspended.")
        check_event(trade)
        child = row["snapshot"]["orders"][leg["order_id"]-1]
        prints = [(t["order_id"],t["qty"],t["price"]) for t in trade["body"]["prints"]]
        if (child["execution_id"] != leg["execution_id"] or child["parent_id"] != p["id"]
                or trade["body"]["order_id"] != child["id"]
                or prints != [(t["order_id"],t["qty"],t["price"]) for t in ev["receipt"]["trades"]]
                or sum(t[1] for t in prints) != leg["filled"]
                or sum(t[1]*t[2] for t in prints) != leg["executed"]):
            raise HistoryError("Venue receipt mismatch. Routing suspended.")
        return self._update(db, p, "confirm", "ack:"+str(leg["slot"]), slot=leg["slot"],
                            execution_id=child["execution_id"])

    def _dispatch(self, db, row, parent_id):
        def parent():
            return row["snapshot"]["orders"][parent_id-1]
        now = self.store.clock()
        for leg in sorted(parent()["legs"], key=lambda l:l["due"]):
            p = parent()
            slot = leg["slot"]
            if leg["state"] == "UNCONFIRMED" and now >= datetime.fromisoformat(leg["confirm_at"]):
                row = self._confirm(db, row, p, leg)
                continue
            if (leg["state"] != "PENDING" or p["status"] not in routing.LIVE
                    or now < datetime.fromisoformat(leg["due"])):
                continue
            symbol, name = p["symbol"], leg["venue"]
            venue = next(v for v in self._books(db, row, symbol) if v["venue"] == name)
            reason = venue["status"]
            if venue["eligible"]:
                market = self.store.depth.current(db, routing.stream(symbol, name),
                                                  row["snapshot"]).state["market"]
                cmd = dict(action="exchange", symbol=symbol, side=p["side"], qty=leg["qty"],
                           price=p["price"], kind="LIMIT", tif="IOC", parent_id=parent_id,
                           slot=slot, venue_id=name, arrival2=slicing.midpoint2(market))
                result = self.store.submit_in(db, f"route:{parent_id}:leg:{slot}", cmd, market=market)
                row = self.store._row(db, False)
                if result["accepted"]:
                    continue
                reason = result["receipt"]["message"]
            row = self._update(db, p, "skip", "skip:"+str(slot), slot=slot, reason=reason)

        p = parent()
        if p["status"] not in routing.LIVE or any(
                l["state"] in ("PENDING","UNCONFIRMED") for l in p["legs"]):
            return row
        if len(p["decisions"]) == 1:
            unavailable = {l["venue"] for l in p["legs"] if l["state"] == "SKIPPED"
                           or l["filled"] < l["qty"]}
            decision = routing.plan(dict(p, qty=p["qty"]-p["filled"]),
                                    self._books(db, row, p["symbol"]), unavailable)
            if decision["routed"]:
                return self._update(db, p, "retry", "retry", decision=decision)
        return self._update(db, p, "finish", "finish")

    def pump(self, refresh=True):
        """One worker per workspace. Multiple dispatchers still serialize on the SQL account."""
        with self.lock:
            symbols = set(self.working)
            if refresh:
                symbols.update(k for k,n in self.subscribers.items() if n>0)
            for symbol in sorted(symbols - self.blocked.keys()):
                if not refresh and symbol in self.next_due and self.store.clock() < self.next_due[symbol]:
                    continue  # Avoid taking a database write lock for every clock poll.
                try:
                    with transaction(self.store.engine) as db:
                        row = self.store._row(db, True)
                        if refresh:
                            self._refresh(db, row, symbol)
                        prior = row["revision"]
                        for p in row["snapshot"]["orders"]:
                            if p["symbol"] == symbol and routing.needs_work(p):
                                row = self._dispatch(db, row, p["id"])
                        if (not refresh and prior == row["revision"] and
                                self.frames.get(symbol,{}).get("revision") == prior):
                            continue
                        frame = self._frame(db, row, symbol)
                    self._publish(frame)
                except HistoryError as exc:
                    self.blocked[symbol] = str(exc)
                    log.error("Stopped multi-venue routing for %s due to inconsistent history.", symbol)
