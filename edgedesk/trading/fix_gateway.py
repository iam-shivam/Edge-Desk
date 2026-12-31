"""Loopback-only FIX 4.4 paper simulator. Run with 'demo', 'recover' or 'serve'."""
import argparse
import asyncio
from contextlib import AsyncExitStack
import re
from time import monotonic

from edgedesk.trading import fix_wire as wire
from edgedesk.trading.fix_recovery import MAX_FRAMES, MAX_GAP, Recovery, comparable, number

LOOPBACK = "127.0.0.1"
MAX_MESSAGES = 500


class Session(Recovery):
    """Ordered broker processing with a bounded gap buffer and retransmission journal."""

    def close(self, text):
        self.stage = "CLOSED"
        return [self.send("5", {58: text})]

    def _missing(self):
        if not self.pending:
            return []
        first = min(self.pending)
        if self.incoming >= first:
            return []
        self.stats["gaps"] += 1
        self.last_gap = [self.incoming, first-1]
        return [self.send("2", {7: self.incoming, 16: first-1})]

    def reconnect(self, raw):
        """Validate the first frame before replacing an interrupted transport."""
        msg = wire.decode(raw)
        seq = int(msg[34])
        if (msg[35] != "A" or (msg[49], msg[56]) != (wire.CLIENT, wire.SERVER)
                or not self.incoming <= seq <= min(self.incoming+MAX_GAP, MAX_MESSAGES)
                or seq in self.pending or (self.incoming == 1 and seq != 1)
                or len(self.frames) >= MAX_FRAMES):
            raise wire.ProtocolError("Expected a valid logon for this journal.")
        self.stage = "NEW"
        if seq == self.incoming:
            replies = self.receive(raw)
        else:
            # Accept the new transport now, but consume its sequence only once
            # the earlier application messages have been processed in order.
            self._logon(msg)
            self.pending[seq] = raw.decode("ascii")
            replies = [self.send("A", {98: 0, 108: self.interval}), *self._missing()]
        if self.stage != "ACTIVE":
            raise wire.ProtocolError("Could not resume this session.")
        return replies

    def _logon(self, msg):
        interval = msg.get(108, "")
        if (msg[35] != "A" or msg.get(98) != "0" or not re.fullmatch("[0-9]{1,3}", interval)
                or not 5 <= int(interval) <= 60 or msg.get(141, "N") not in ("Y", "N")
                or (self.incoming > 1 and msg.get(141) == "Y")
                or set(msg).difference(wire.HEADER, {98, 108, 141})):
            raise wire.ProtocolError("Expected a valid logon without a session reset.")
        self.interval, self.stage = int(interval), "ACTIVE"
        if self.incoming > 1:
            self.stats["reconnects"] += 1

    def receive(self, raw):
        if self.stage == "CLOSED":
            raise wire.ProtocolError("Session closed.")
        try:
            msg = wire.decode(raw)
        except wire.ProtocolError:
            self.stage = "CLOSED"
            raise
        if (msg[49], msg[56]) != (wire.CLIENT, wire.SERVER):
            return self.close("Wrong session identity.")
        if 553 in msg or 554 in msg:
            return self.close("Credentials are not supported.")
        if self.incoming > MAX_MESSAGES or len(self.frames) >= MAX_FRAMES:
            return self.close("Simulation limit reached.")
        seq = int(msg[34])
        if self.stage == "NEW" and (msg[35] != "A" or seq != self.incoming):
            return self.close(f"Log on at sequence {self.incoming}.")
        if seq < self.incoming:
            if msg.get(43) != "Y":
                return self.close(f"Expected sequence {self.incoming}.")
            old = self.inbox.get(seq)
            if not old or comparable(wire.decode(old)) != comparable(msg):
                return self.close("Conflicting duplicate or previously skipped sequence.")
            self.stats["duplicates"] += 1
            self._record("DUP", raw, msg)
            return []
        if seq > self.incoming:
            if seq-self.incoming > MAX_GAP or msg[35] == "A":
                return self.close("Sequence outside the recovery window.")
            prior = self.pending.get(seq)
            if prior and comparable(wire.decode(prior.encode("ascii"))) != comparable(msg):
                return self.close("Conflicting buffered message.")
            self.pending[seq] = raw.decode("ascii")
            return self._missing() if not prior else []
        replies, buffered = [], False
        while self.stage != "CLOSED":
            replies.extend(self._ordered(raw, msg, buffered))
            if self.incoming not in self.pending or self.stage == "CLOSED":
                break
            raw = self.pending.pop(self.incoming).encode("ascii")
            msg = wire.decode(raw)
            buffered = True
        if self.stage == "ACTIVE":
            replies.extend(self._missing())
        return replies

    def _ordered(self, raw, msg, buffered=False):
        kind = msg[35]
        if self.stage == "NEW":
            try:
                self._logon(msg)
            except wire.ProtocolError as exc:
                return self.close(str(exc))
        elif kind == "A" and not buffered:
            return self.close("Already logged on.")
        if kind == "4":
            try:
                nxt = number(msg.get(36, ""))
            except wire.ProtocolError:
                return self.close("Invalid gap fill.")
            if (msg.get(123) != "Y" or msg.get(43) != "Y" or not self.incoming < nxt <= MAX_MESSAGES+1
                    or nxt-self.incoming > MAX_GAP or any(i < nxt for i in self.pending)):
                return self.close("Unsafe sequence reset.")
            self._record("IN", raw, msg)
            self.incoming = nxt
            self.stats["gap_fills"] += 1
            return []
        self.incoming += 1
        self._record("IN", raw, msg)
        if kind == "A":
            if buffered:
                return []
            fields = {98: 0, 108: self.interval}
            if msg.get(141) == "Y":
                fields[141] = "Y"
            return [self.send("A", fields)]
        if kind == "5":
            return self.close("Paper session closed.")
        if kind == "0":
            return []
        if kind == "1" and 112 in msg:
            return [self.send("0", {112: msg[112]})]
        if kind == "2":
            try:
                return self.resend(number(msg.get(7, "")), number(msg.get(16, "")))
            except wire.ProtocolError:
                return [self.send("3", {45: msg[34], 372: kind, 373: 5, 58: "Invalid resend range."})]
        if kind == "1":
            return [self.send("3", {45: msg[34], 372: kind, 373: 1, 58: "Missing TestReqID."})]
        app = {k:v for k,v in msg.items() if k not in (43, 122)}
        reports = self.broker.handle(app)
        self.capture()
        return [self.send(k, fields) for k, fields in reports]


async def handle(reader, writer, store=None, drop_at=None):
    """Serial processing, one read task even when a frame spans an idle timeout."""
    session = Session()
    pending = None
    last_rx = last_tx = monotonic()
    probe, probe_at = None, 0

    async def apply(operation):
        nonlocal session
        if store is None:
            return operation(session)
        book, replies = await asyncio.to_thread(store.run, "tcp", lambda book: operation(book.session))
        session = book.session
        return replies

    try:
        while session.stage != "CLOSED":
            if pending is None:
                pending = asyncio.create_task(wire.read_frame(reader))
            seconds = session.interval
            done, _ = await asyncio.wait([pending], timeout=1)
            tick = monotonic()
            if probe and tick - probe_at >= seconds:
                replies = await apply(lambda s: s.close("Test request timed out."))
            elif done:
                raw, pending = pending.result(), None
                if probe:
                    incoming = wire.decode(raw)
                    if incoming.get(112) == probe and incoming[35] == "0":
                        probe = None
                initial = store is not None and session.stage == "NEW"
                interrupt = drop_at is not None and session.incoming == drop_at and not initial

                def accept(s):
                    if initial:
                        return s.reconnect(raw)
                    s.drop_once = interrupt
                    return s.receive(raw)

                replies = await apply(accept)
                if interrupt and session.undelivered:
                    return  # Isolated drill only. Commit before losing the reply.
                last_rx = tick
            elif session.stage == "NEW":
                if tick - last_rx > 10:
                    return
                continue
            elif not probe and tick - last_rx >= seconds * 1.5:
                probe, probe_at = f"TEST{session.outgoing}", tick
                replies = await apply(lambda s: [s.send("1", {112: probe})])
            elif tick - last_tx >= seconds:
                replies = await apply(lambda s: [s.send("0")])
            else:
                continue
            if replies:
                writer.writelines(replies)
                await asyncio.wait_for(writer.drain(), timeout=5)
                last_tx = monotonic()
    except (asyncio.IncompleteReadError, ConnectionError, wire.ProtocolError, TimeoutError):
        pass
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            pass


async def listen(port=0, *, store=None, drop_at=None):
    clients = set()

    async def connect(reader, writer):
        if len(clients) >= (1 if store is not None else 8):
            writer.close()
            await writer.wait_closed()
            return
        task = asyncio.current_task()
        clients.add(task)
        try:
            await handle(reader, writer, store, drop_at)
        finally:
            clients.discard(task)

    return await asyncio.start_server(connect, LOOPBACK, port, limit=8192)


def scenario():
    return [
        ("A", {98: 0, 108: 30}, ["A"]),
        ("D", {11: "BUY1", 55: "INFY", 54: 1, 38: 100, 40: 2, 44: "100.00", 59: 1}, ["8", "8"]),
        ("U1", {11: "FLOW1", 55: "INFY", 54: 2, 38: 10}, ["8", "U2"]),
        ("F", {11: "CANCEL1", 41: "BUY1", 55: "INFY", 54: 1, 38: 100}, ["8"]),
        ("H", {11: "BUY1", 55: "INFY", 54: 1}, ["8"]),
        ("1", {112: "PING"}, ["0"]),
        ("5", {}, ["5"]),
    ]


async def demo(verbose=True):
    """Exercise a real TCP client and server on an OS-assigned loopback port."""
    server = await listen()
    reports = []
    async with server:
        reader, writer = await asyncio.open_connection(LOOPBACK, server.sockets[0].getsockname()[1])
        try:
            for seq, (kind, fields, responses) in enumerate(scenario(), 1):
                if kind in ("D", "F"):
                    fields[60] = wire.utc()
                raw = wire.encode(kind, seq, fields)
                writer.write(raw)
                await writer.drain()
                if verbose:
                    print("CLIENT", raw.decode().replace("\x01", "|"))
                for expected in responses:
                    frame = await asyncio.wait_for(wire.read_frame(reader), 5)
                    msg = wire.decode(frame)
                    if (msg[35], msg[49], msg[56], msg[34]) != (
                            expected, wire.SERVER, wire.CLIENT, str(len(reports)+1)):
                        raise RuntimeError("Unexpected FIX reply.")
                    reports.append(msg)
                    if verbose:
                        print("PAPER ", frame.decode().replace("\x01", "|"))
        finally:
            writer.close()
            await writer.wait_closed()
    if ([(m[32], m[31]) for m in reports if m.get(150) == "F"] != [("40","100.00"),("10","100.00")]
            or reports[5][39] != "4" or reports[6][14] != "50" or reports[6][151] != "0"
            or reports[7][112] != "PING"):
        raise RuntimeError("Unexpected simulated execution.")
    return reports


async def main(args):
    if args.mode == "demo":
        await demo(not args.quiet)
        print("PASS | FIX 4.4 loopback | INFY 100 ordered | 40 + 10 filled | 50 cancelled | 0 working")
        return
    if args.mode == "recover":
        from edgedesk.trading.fix_drill import recovery_demo
        result = await asyncio.wait_for(recovery_demo(), 20)
        if not args.quiet:
            for step in result["steps"]:
                print(step)
        print("PASS | FIX recovery | 2 matched fills | 50 shares | 0 breaks | no duplicate postings")
        return
    store = None
    if args.state:
        from edgedesk.trading.fix_store import private_store
        store = private_store(args.state)
    try:
        async with AsyncExitStack() as stack:
            server = await stack.enter_async_context(await listen(args.port, store=store))
            if args.drop_port:
                from edgedesk.trading import fix_subscriber
                await stack.enter_async_context(await fix_subscriber.listen(store, args.drop_port))
                print(f"Read-only drop copy | {LOOPBACK}:{args.drop_port} | DROP -> VENUE", flush=True)
            print(f"Paper only | FIX.4.4 | {LOOPBACK}:{args.port} | EDGEDESK -> PAPER | Ctrl+C to stop", flush=True)
            await server.serve_forever()
    finally:
        if store:
            store.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "recover", "serve"))
    parser.add_argument("--state", help="Dedicated .sqlite3 journal for a single simulated TCP peer")
    parser.add_argument("--port", type=int, default=9876)
    parser.add_argument("--drop-port", type=int, help="Read-only loopback drop-copy port for --state")
    parser.add_argument("--quiet", action="store_true")
    options = parser.parse_args()
    if options.state and options.mode != "serve":
        parser.error("Only serve accepts --state.")
    if options.drop_port is not None and (not options.state or options.port==options.drop_port
                                          or not 1024 <= options.drop_port <= 65535):
        parser.error("Use --state and a distinct local port between 1024 and 65535 for drop copy.")
    if not 1024 <= options.port <= 65535:
        parser.error("Use a local port between 1024 and 65535.")
    try:
        asyncio.run(main(options))
    except KeyboardInterrupt:
        pass
    except ImportError:
        parser.exit(1, "Install requirements.txt for persistence and recovery.\n")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Could not run the local FIX simulator: {exc}\n")
