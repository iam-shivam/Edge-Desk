"""FIX session journal and a second view of fills decoded from the outbound wire."""
from collections import deque
from decimal import Decimal, InvalidOperation
import re

from edgedesk.trading import fix_wire as wire
from edgedesk.trading.fix_broker import Broker
from edgedesk.trading import fix_lifecycle as lifecycle

ADMIN = {"0", "1", "2", "4", "5", "A"}
MAX_GAP = 64
MAX_REPLAY = 256
MAX_FRAMES = 8000


def number(raw):
    if not re.fullmatch("[0-9]{1,9}", raw):
        raise wire.ProtocolError("Invalid FIX range.")
    return int(raw)


def comparable(msg):
    return msg[35], wire.payload(msg)


class ExecutionMonitor:
    """Compare independent matcher prints and broker reports without posting money."""

    def __init__(self):
        self.reports = {}
        self.conflicts = {}
        self.duplicates = 0

    def observe(self, raw):
        msg = wire.decode(raw)
        if msg[35] != "8" or msg.get(150) not in ("F", "G", "H"):
            return
        key = msg.get(17)
        if not key:
            raise wire.ProtocolError("Fill missing ExecID.")
        try:
            px = Decimal(msg[31])*100
            if not px.is_finite() or not 0 < px <= 100_000_000 or px != int(px):
                raise ValueError
            record = dict(order=msg[37], symbol=msg[55], side=msg[54], qty=number(msg[32]),
                          price=int(px), cumulative=number(msg[14]))
            if msg[150] != "F":
                record.update(event=msg[150], ref=msg[19], reason=msg.get(58,""))
        except (InvalidOperation, KeyError, ValueError) as error:
            raise wire.ProtocolError("Invalid execution details.") from error
        if key not in self.reports:
            self.reports[key] = record
        elif self.reports[key] == record:
            self.duplicates += 1
        else:
            # Keep both versions as evidence. A replay cannot rewrite a posted fill.
            self.conflicts[key] = record

    def compare(self, matches):
        rows, breaks, confirmed, gross = [], [], 0, 0
        effective = set(lifecycle.active(matches).values())
        for key in sorted(set(matches) | set(self.reports), reverse=True):
            left = matches.get(key)
            right = self.conflicts.get(key, self.reports.get(key))
            differences = [k for k in left if left[k] != right.get(k)] if left and right else []
            status = ("CONFLICT" if key in self.conflicts else "UNEXPECTED" if not left else
                      "MISSING" if not right else "MISMATCH" if differences else "MATCHED")
            row = dict(execution=key, status=status, venue=left, report=right, fields=differences)
            if status == "MATCHED":
                if key in effective:
                    confirmed += left["qty"]
                    gross += left["qty"] * left["price"]
            else:
                breaks.append(row)
            rows.append(row)
        return dict(venue=len(matches), reports=len(self.reports), matched=len(rows)-len(breaks),
                    shares=confirmed, gross=gross, duplicates=self.duplicates, exceptions=len(breaks),
                    rows=breaks + [r for r in rows if r["status"] == "MATCHED"][:25])


class Recovery:
    """One logical FIX session can span multiple physical connections."""

    def __init__(self):
        self.broker = Broker()
        self.incoming = self.outgoing = 1
        self.stage = "NEW"
        self.interval = 30
        self.trace = deque(maxlen=100)
        self.frames = []
        self.inbox, self.sent, self.pending = {}, {}, {}
        self.monitor = ExecutionMonitor()
        self.copies = []
        self.observer = ExecutionMonitor()
        self.stats = dict(gaps=0, gap_fills=0, replays=0, duplicates=0, reconnects=0, recovered=0)
        self.last_gap = None
        self.drop_once = False
        self.undelivered = []

    def checkpoint(self):
        return dict(broker=self.broker.checkpoint(), incoming=self.incoming, outgoing=self.outgoing,
                    stage=self.stage, interval=self.interval, stats=self.stats,
                    pending={str(seq): frame for seq, frame in self.pending.items()},
                    monitor=vars(self.monitor), last_gap=self.last_gap, undelivered=self.undelivered,
                    copies=self.copies)

    @classmethod
    def restore(cls, data, frames):
        s = cls()
        s.broker = Broker.restore(data["broker"])
        s.incoming, s.outgoing = data["incoming"], data["outgoing"]
        s.stage, s.interval = data["stage"], data["interval"]
        s.stats, s.last_gap = data["stats"], data["last_gap"]
        s.undelivered = data["undelivered"]
        s.pending = {int(n):raw for n,raw in data["pending"].items()}
        monitor = data["monitor"]
        s.monitor.reports = monitor["reports"]
        s.monitor.conflicts = monitor["conflicts"]
        s.monitor.duplicates = monitor["duplicates"]
        for direction, frame in frames:
            raw = frame.encode("ascii")
            s._record(direction, raw, wire.decode(raw))
        if len(s.sent) != s.outgoing - 1 or max(s.sent, default=0) != s.outgoing - 1:
            raise ValueError("Incomplete outbound FIX history.")
        if "copies" not in data:
            # Bootstrap legacy sessions from venue prints, preserving their original timestamps.
            times = {m[17]:m[52] for raw in s.sent.values() if (m:=wire.decode(raw)).get(150) == "F"}
            s.capture(times)
        else:
            for sequence, frame in enumerate(data["copies"], 1):
                raw = frame.encode("ascii")
                msg = wire.decode(raw)
                if (msg[49],msg[56],int(msg[34])) != ("VENUE","DROP",sequence):
                    raise ValueError("Unexpected drop copy identity or sequence.")
                s.observer.observe(raw)
                s.copies.append(frame)
        return s

    def capture(self, times=None):
        """Generate the secondary feed directly from venue records, before broker delivery."""
        from edgedesk.trading.fix_drop import encode_copy
        for key in sorted(self.broker.matches):
            if key not in self.observer.reports:
                raw = encode_copy(self.broker, key, len(self.copies)+1, (times or {}).get(key))
                self.observer.observe(raw)
                self.copies.append(raw.decode("ascii"))

    def _record(self, way, raw, msg):
        seq = int(msg[34])
        self.frames.append((way, raw.decode("ascii")))
        if way == "OUT" and msg.get(43) != "Y":
            self.sent[seq] = raw
        if way == "IN":
            self.inbox[seq] = raw
        self.trace.append(dict(direction=way, seq=seq, time=msg[52], kind=msg[35],
                               wire=raw.decode("ascii").replace("\x01", "|")))

    def send(self, kind, fields=None):
        raw = wire.encode(kind, self.outgoing, fields, sender=wire.SERVER, target=wire.CLIENT)
        msg = wire.decode(raw)
        self._record("OUT", raw, msg)
        if self.drop_once and kind == "8" and msg.get(150) in ("F", "G", "H"):
            self.undelivered.append(self.outgoing)
            self.drop_once = False
        else:
            self.monitor.observe(raw)
        self.outgoing += 1
        return raw

    def resend(self, begin, end):
        """Preserve original sequence numbers. Skip session traffic with gap fills."""
        end = end or self.outgoing - 1
        if not 1 <= begin <= end < self.outgoing or end - begin >= MAX_REPLAY:
            raise wire.ProtocolError("Invalid resend range.")
        replies = []
        seq = begin
        while seq <= end:
            msg = wire.decode(self.sent[seq])
            if msg[35] in ADMIN:
                nxt = seq+1
                while nxt <= end and wire.decode(self.sent[nxt])[35] in ADMIN:
                    nxt += 1
                raw = wire.encode("4", seq, {123: "Y", 36: nxt}, sender=wire.SERVER,
                                  target=wire.CLIENT, original=msg[52])
                self.stats["gap_fills"] += 1
                seq = nxt
            else:
                raw = wire.replay(self.sent[seq])
                self.monitor.observe(raw)
                if seq in self.undelivered:
                    self.undelivered.remove(seq)
                    self.stats["recovered"] += 1
                self.stats["replays"] += 1
                seq += 1
            self._record("OUT", raw, wire.decode(raw))
            replies.append(raw)
        return replies

    def recover_delivery(self):
        """Rebuild only the missing report side. Never resubmit an order."""
        for seq in self.undelivered.copy():
            self.resend(seq, seq)

    def recovery_view(self):
        return dict(**self.stats, queued=len(self.pending), frames=len(self.frames),
                    last_gap=self.last_gap, pending_reports=len(self.undelivered))

    def snapshot(self):
        from edgedesk.trading.fix_drop import monitoring
        view = self.broker.snapshot()
        return dict(stage=self.stage, incoming=self.incoming, outgoing=self.outgoing,
                    trace=list(self.trace), recovery=self.recovery_view(),
                    reconciliation=self.monitor.compare(self.broker.matches), **view, **monitoring(self, view))
