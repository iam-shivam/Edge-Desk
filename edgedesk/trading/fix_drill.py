"""Local recovery exercise with a separate client and a disposable on-disk broker."""
import asyncio
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from edgedesk.trading import fix_wire as wire
from edgedesk.trading.fix_gateway import listen, LOOPBACK, scenario
from edgedesk.trading.fix_recovery import ExecutionMonitor, MAX_REPLAY
from edgedesk.trading.fix_store import private_store


class PaperPeer:
    """Bounded loopback initiator. On EOF recover missing replies, never re-order."""

    def __init__(self, port):
        self.port = port
        self.reader = self.writer = None
        self.outgoing = self.incoming = 1
        self.monitor = ExecutionMonitor()
        self.resumed = 0
        self.replayed = []

    async def close(self):
        if self.writer:
            self.writer.close()
            with suppress(ConnectionError):
                await self.writer.wait_closed()
            self.writer = None

    async def send(self, kind, fields):
        msg = wire.encode(kind, self.outgoing, fields)
        self.writer.write(msg)
        await self.writer.drain()
        self.outgoing += 1
        return msg

    async def read(self):
        raw = await asyncio.wait_for(wire.read_frame(self.reader), 3)
        msg = wire.decode(raw)
        if (msg[49], msg[56]) != (wire.SERVER, wire.CLIENT):
            raise wire.ProtocolError("Unexpected paper peer.")
        return raw, msg

    async def fetch(self, first, last):
        """Read a bounded range including any skipped admin messages."""
        while first <= last:
            end = min(first+MAX_REPLAY-1, last)
            await self.send("2", {7: first, 16: end})
            while first <= end:
                raw, msg = await self.read()
                if int(msg[34]) != first or msg.get(43) != "Y":
                    raise wire.ProtocolError("Invalid replay.")
                if msg[35] == "4":
                    nxt = int(msg[36])
                    if msg.get(123) != "Y" or not first < nxt <= end+1:
                        raise wire.ProtocolError("Invalid replay gap.")
                    first = nxt
                else:
                    self.monitor.observe(raw)
                    self.replayed.append(first)
                    first += 1

    async def connect(self):
        for delay in (0, 0.05, 0.15, 0.35):
            await self.close()
            if delay:
                await asyncio.sleep(delay)
            try:
                self.reader, self.writer = await asyncio.wait_for(
                    asyncio.open_connection(LOOPBACK, self.port), 2)
                await self.send("A", {98: 0, 108: 30})
                _, logon = await self.read()
                seq = int(logon[34])
                if logon[35] != "A" or seq < self.incoming:
                    raise wire.ProtocolError("Unexpected recovery logon.")
                if seq > self.incoming:
                    await self.fetch(self.incoming, seq-1)
                self.incoming = seq+1
                return
            except (OSError, asyncio.IncompleteReadError):
                continue
        raise RuntimeError("Local reconnect attempts exhausted.")

    async def expect(self, expected, *, on_loss=None):
        try:
            raw, msg = await self.read()
        except (ConnectionError, asyncio.IncompleteReadError):
            self.resumed += 1
            if on_loss:
                await on_loss()
            await self.connect()
            return None
        if (msg[35], int(msg[34])) != (expected, self.incoming):
            raise wire.ProtocolError("Unexpected paper reply.")
        self.incoming += 1
        self.monitor.observe(raw)
        return msg


async def exercise(store, peer):
    async def snapshot():
        book, _ = await asyncio.to_thread(store.run, "tcp", lambda book: None)
        return book.session

    await peer.connect()
    _, (_, order, _), (_, flow, _), (_, cancel, _), *_ = scenario()
    await peer.send("D", {**order, 60: wire.utc()})
    await peer.expect("8")
    await peer.expect("8")
    lost = await peer.send("U1", flow)
    # Capture both sides at EOF before the automatic reconnect fetches replies.
    interrupted = before = None

    async def inspect_gap():
        nonlocal interrupted, before
        interrupted = await snapshot()
        before = peer.monitor.compare(interrupted.broker.matches)
        if before["exceptions"] != 1 or before["rows"][0]["status"] != "MISSING":
            raise RuntimeError("The client did not detect the missing report.")

    if await peer.expect("8", on_loss=inspect_gap) is not None or peer.replayed != [4, 5]:
        raise RuntimeError("Missing replies were not recovered.")
    # Replay both directions. A duplicate client instruction must not match again.
    peer.writer.write(wire.replay(lost))
    await peer.writer.drain()
    await peer.fetch(4, 4)
    restored = await snapshot()
    if restored.broker.checkpoint() != interrupted.broker.checkpoint():
        raise RuntimeError("Recovery changed the order book or ledger.")
    await peer.send("F", {**cancel, 60: wire.utc()})
    await peer.expect("8")
    await peer.send("5", {})
    await peer.expect("5")
    session = await snapshot()
    view = session.snapshot()
    after = peer.monitor.compare(session.broker.matches)
    stats = view["recovery"]
    if (after != view["reconciliation"] or after["matched"] != 2 or after["shares"] != 50
            or after["exceptions"] or after["duplicates"] != 1 or not view["integrity"]["ok"]
            or stats["pending_reports"] or stats["recovered"] != 1 or stats["duplicates"] != 1
            or stats["reconnects"] != 1 or peer.resumed != 1 or view["summary"]["reserved"]
            or view["summary"]["available"] != 9_500_000 or view["positions"][0]["qty"] != 50):
        raise RuntimeError("Recovery accounting checks failed.")
    return dict(ok=True, mode="paper", transport="loopback", before=before, reconciliation=after,
                recovery=stats, summary=view["summary"], replayed=peer.replayed, steps=[
                    "Buy 100 INFY and receive the first 40 shares.",
                    "Disconnect after the next 10 shares fill. One report is missing.",
                    "Reconnect and request messages 4 and 5 from the SQLite journal.",
                    "Repeat the instruction and the report. Cash and holdings stay unchanged.",
                    "Cancel 50 unfilled shares. Both fills reconcile with zero breaks."])


async def recovery_demo():
    with TemporaryDirectory(prefix="edgedesk-paper-") as directory:
        store = await asyncio.to_thread(private_store, Path(directory)/"drill.sqlite3")
        try:
            server = await listen(store=store, drop_at=3)
            async with server:
                peer = PaperPeer(server.sockets[0].getsockname()[1])
                try:
                    return await exercise(store, peer)
                finally:
                    await peer.close()
        finally:
            store.engine.dispose()
