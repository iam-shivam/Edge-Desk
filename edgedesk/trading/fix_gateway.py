"""Loopback-only FIX 4.4 paper simulator. Run with 'demo' or 'serve'."""
import argparse
import asyncio
from collections import deque
import re
from time import monotonic

from edgedesk.trading import fix_wire as wire
from edgedesk.trading.fix_broker import Broker

LOOPBACK = "127.0.0.1"
MAX_MESSAGES = 500


class Session:
    """One bounded connection. No shared account, replay store or live venue."""

    def __init__(self):
        self.broker = Broker()
        self.incoming = self.outgoing = 1
        self.stage = "NEW"
        self.interval = 30
        self.trace = deque(maxlen=100)

    def _record(self, way, raw, msg):
        self.trace.append(dict(direction=way, seq=int(msg[34]), time=msg[52], kind=msg[35],
                               wire=raw.decode("ascii").replace("\x01", "|")))

    def send(self, kind, fields=None):
        raw = wire.encode(kind, self.outgoing, fields, sender=wire.SERVER, target=wire.CLIENT)
        self._record("OUT", raw, wire.decode(raw))
        self.outgoing += 1
        return raw

    def close(self, text):
        self.stage = "CLOSED"
        return [self.send("5", {58: text})]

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
        if int(msg[34]) != self.incoming:
            return self.close(f"Expected sequence {self.incoming}. Start a fresh simulation.")
        if self.incoming > MAX_MESSAGES:
            return self.close("Simulation limit reached.")
        kind = msg[35]
        # Reject unsupported logon fields before retaining any logon in the tape.
        if self.stage == "NEW":
            interval = msg.get(108, "")
            if (kind != "A" or msg.get(98) != "0" or not re.fullmatch("[0-9]{1,3}", interval)
                    or not 5 <= int(interval) <= 60 or msg.get(141, "N") not in ("Y", "N")
                    or set(msg).difference(wire.HEADER, {98, 108, 141})):
                return self.close("Expected logon with EncryptMethod 0 and HeartBtInt 5-60.")
            self.interval, self.stage = int(interval), "ACTIVE"
        elif kind == "A":
            return self.close("Already logged on.")
        self.incoming += 1
        self._record("IN", raw, msg)
        if kind == "A":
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
        if kind in ("1", "2", "4"):
            return [self.send("3", {45: msg[34], 372: kind, 373: "1" if kind == "1" else "11",
                                    58: "Missing TestReqID or unsupported session operation."})]
        return [self.send(k, fields) for k, fields in self.broker.handle(msg)]

    def snapshot(self):
        return dict(stage=self.stage, incoming=self.incoming, outgoing=self.outgoing,
                    trace=list(self.trace), **self.broker.snapshot())


async def handle(reader, writer):
    """Serial processing, one read task even when a frame spans an idle timeout."""
    session = Session()
    pending = None
    last_rx = last_tx = monotonic()
    probe, probe_at = None, 0
    try:
        while session.stage != "CLOSED":
            if pending is None:
                pending = asyncio.create_task(wire.read_frame(reader))
            seconds = session.interval
            done, _ = await asyncio.wait([pending], timeout=1)
            tick = monotonic()
            if probe and tick - probe_at >= seconds:
                replies = session.close("Test request timed out.")
            elif done:
                raw, pending = pending.result(), None
                if probe:
                    incoming = wire.decode(raw)
                    if incoming.get(112) == probe and incoming[35] == "0":
                        probe = None
                replies = session.receive(raw)
                last_rx = tick
            elif session.stage == "NEW":
                if tick - last_rx > 10:
                    return
                continue
            elif not probe and tick - last_rx >= seconds * 1.5:
                probe, probe_at = f"TEST{session.outgoing}", tick
                replies = [session.send("1", {112: probe})]
            elif tick - last_tx >= seconds:
                replies = [session.send("0")]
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


async def listen(port=0):
    clients = set()

    async def connect(reader, writer):
        if len(clients) >= 8:
            writer.close()
            await writer.wait_closed()
            return
        task = asyncio.current_task()
        clients.add(task)
        try:
            await handle(reader, writer)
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
    server = await listen(args.port)
    async with server:
        print(f"Paper only | FIX.4.4 | {LOOPBACK}:{args.port} | EDGEDESK -> PAPER | Ctrl+C to stop", flush=True)
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "serve"))
    parser.add_argument("--port", type=int, default=9876)
    parser.add_argument("--quiet", action="store_true")
    options = parser.parse_args()
    if not 1024 <= options.port <= 65535:
        parser.error("Use a local port between 1024 and 65535.")
    try:
        asyncio.run(main(options))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        parser.exit(1, f"Could not run the local FIX simulator: {exc}\n")
