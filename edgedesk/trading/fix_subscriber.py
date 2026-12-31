"""Independent loopback drop-copy connections for the persistent paper FIX peer."""
import asyncio
from contextlib import suppress
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from edgedesk.trading import fix_wire as wire
from edgedesk.trading.fix_recovery import ADMIN, MAX_REPLAY, number

SENDER, TARGET = "VENUE", "DROP"


async def handle(reader, writer, store):
    """New FIX session per subscriber. 9001 is the durable venue cursor, not MsgSeqNum."""
    sent = {}
    incoming, cursor, revision = 1, 0, -1
    next_read = None
    interval = 30
    last_rx = last_tx = monotonic()

    def send(kind, fields=None):
        nonlocal last_tx
        seq = len(sent)+1
        raw = wire.encode(kind,seq,fields,sender=SENDER,target=TARGET)
        sent[seq] = raw
        writer.write(raw)
        last_tx = monotonic()

    def resend(first, last):
        last = last or len(sent)
        if not 1 <= first <= last <= len(sent) or last-first >= MAX_REPLAY:
            raise wire.ProtocolError("Invalid drop-copy range.")
        for seq in range(first,last+1):
            msg = wire.decode(sent[seq])
            if msg[35] in ADMIN:
                writer.write(wire.encode("4",seq,{123:"Y",36:seq+1},sender=SENDER,
                                         target=TARGET,original=msg[52]))
            else:
                writer.write(wire.replay(sent[seq]))

    def validate(raw):
        nonlocal incoming, last_rx
        m = wire.decode(raw)
        if ((m[49],m[56],int(m[34])) != (TARGET,SENDER,incoming)
                or 553 in m or 554 in m or 43 in m):
            raise wire.ProtocolError("Invalid subscriber session.")
        last_rx = monotonic()
        incoming += 1
        return m

    try:
        first = validate(await asyncio.wait_for(wire.read_frame(reader),5))
        if (first[35] != "A" or first.get(98)!="0" or
                set(wire.payload(first)) - {98,108,9001}):
            raise wire.ProtocolError("Expected a drop-copy logon.")
        interval = number(first.get(108,""))
        cursor = number(first.get(9001,"0"))
        if not 5 <= interval <= 60:
            raise wire.ProtocolError("Invalid heartbeat interval.")
        book = await asyncio.to_thread(store.read,"tcp")
        if cursor > (len(book.session.copies) if book else 0):
            raise wire.ProtocolError("Cursor beyond the last execution.")
        send("A",{98:0,108:interval,9001:cursor})
        while len(sent) < 10000 and incoming < 10000:
            if next_read is None:
                next_read = asyncio.create_task(wire.read_frame(reader))
            ready,_ = await asyncio.wait([next_read],timeout=0 if revision<0 else .35)
            if ready:
                msg = validate(next_read.result())
                next_read = None
                kind = msg[35]
                if kind == "5":
                    send("5")
                    break
                if kind == "1" and 112 in msg:
                    send("0",{112:msg[112]})
                elif kind == "2":
                    resend(number(msg.get(7,"")),number(msg.get(16,"")))
                elif kind != "0":
                    send("5",{58:"Read-only drop copy. Trading is disabled."})
                    break
            if monotonic()-last_rx > 2*interval:
                send("5",{58:"Heartbeat timeout."})
                break
            if await asyncio.to_thread(store.revision,"tcp") != revision:
                book = await asyncio.to_thread(store.read,"tcp")
                revision = book.revision if book else 0
                if book:
                    for frame in book.session.copies[cursor:]:
                        report = wire.decode(frame.encode("ascii"))
                        cursor += 1
                        send("8",{**wire.payload(report),60:report[52],9001:cursor})
                        if cursor%64==0:
                            await asyncio.wait_for(writer.drain(),5)
            if monotonic()-last_tx >= interval:
                send("0")
            await asyncio.wait_for(writer.drain(),5)
        await asyncio.wait_for(writer.drain(),5)
    except (asyncio.IncompleteReadError, OSError, SQLAlchemyError, ValueError):
        pass
    finally:
        if next_read is not None:
            next_read.cancel()
            await asyncio.gather(next_read,return_exceptions=True)
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()


async def listen(store, port=0):
    subscribers = set()

    async def connect(reader, writer):
        if len(subscribers) >= 4:
            writer.close()
            return
        task = asyncio.current_task()
        subscribers.add(task)
        try:
            await handle(reader, writer, store)
        finally:
            subscribers.discard(task)

    return await asyncio.start_server(connect,"127.0.0.1",port,limit=8192)
