"""Bounded FIX 4.4 tag-value codec for the Edge Desk paper profile."""
import asyncio
from datetime import datetime, timezone
import re

SOH = b"\x01"
BEGIN = b"8=FIX.4.4\x019="
MAX_BODY = 4096
HEADER = (35, 49, 56, 34, 52)
CLIENT, SERVER = "EDGEDESK", "PAPER"


class ProtocolError(ValueError):
    """The session must end without passing this frame to the broker."""


def utc():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H:%M:%S.%f")[:-3]


def timestamp(value):
    if not re.fullmatch(r"[0-9]{8}-[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{3})?", value):
        raise ProtocolError("Expected a UTC timestamp.")
    try:
        datetime.strptime(value[:17], "%Y%m%d-%H:%M:%S")
    except ValueError as exc:
        raise ProtocolError("Invalid UTC timestamp.") from exc


def encode(kind, seq, fields=None, *, sender=CLIENT, target=SERVER, original=None, sent_at=None):
    values = {35: kind, 49: sender, 56: target, 34: seq}
    if original is not None:
        timestamp(original)
        values[43] = "Y"
    values[52] = sent_at or utc()
    timestamp(values[52])
    if original is not None:
        values[122] = original
    for tag, value in (fields or {}).items():
        if tag in values or tag in (8, 9, 10) or type(tag) is not int or not 0 < tag < 100000:
            raise ProtocolError("Invalid or repeated tag.")
        values[tag] = value
    if not all(re.fullmatch(r"[ -~]{1,256}", str(v)) for v in values.values()):
        raise ProtocolError("Only printable ASCII fields are supported.")
    body = b"".join(f"{k}={v}".encode("ascii") + SOH for k, v in values.items())
    if len(body) > MAX_BODY:
        raise ProtocolError("Frame too large.")
    raw = BEGIN + str(len(body)).encode() + SOH + body
    return raw + b"10=%03d" % (sum(raw) % 256) + SOH


def length(prefix):
    if not prefix.startswith(BEGIN) or not prefix.endswith(SOH):
        raise ProtocolError("Expected FIX.4.4 and BodyLength.")
    size = prefix[len(BEGIN):-1]
    if not re.fullmatch(rb"[0-9]{1,5}", size) or not 1 <= int(size) <= MAX_BODY:
        raise ProtocolError("Invalid BodyLength.")
    return int(size)


def decode(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BODY + 32:
        raise ProtocolError("Invalid frame.")
    start = raw.find(SOH, len(BEGIN)) + 1
    if length(raw[:start]) != len(raw) - start - 7 or raw[-8:-7] != SOH:
        raise ProtocolError("BodyLength mismatch.")
    if raw[-7:] != b"10=%03d" % (sum(raw[:-7]) % 256) + SOH:
        raise ProtocolError("CheckSum mismatch.")
    fields = {}
    for pair in raw[start:-8].split(SOH):
        tag, _, value = pair.partition(b"=")
        if not re.fullmatch(rb"[1-9][0-9]{0,4}", tag) or not re.fullmatch(rb"[ -~]{1,256}", value):
            raise ProtocolError("Invalid field.")
        key = int(tag)
        if key in fields or key in (8, 9, 10):
            raise ProtocolError("Duplicate or misplaced tag.")
        fields[key] = value.decode("ascii")
    header = (35, 49, 56, 34, 43, 52) if 43 in fields else HEADER
    if tuple(fields)[:len(header)] != header or not re.fullmatch("[1-9][0-9]{0,8}", fields[34]):
        raise ProtocolError("Invalid header or sequence.")
    timestamp(fields[52])
    if fields.get(43, "N") not in ("Y", "N") or (fields.get(43) == "Y") != (122 in fields):
        raise ProtocolError("Expected a complete retransmission header.")
    if 122 in fields:
        timestamp(fields[122])
    return fields


def payload(msg):
    return {k:v for k,v in msg.items() if k not in HEADER and k not in (43, 122)}


def replay(raw):
    msg = decode(raw)
    return encode(msg[35], int(msg[34]), payload(msg), sender=msg[49], target=msg[56],
                  original=msg.get(122, msg[52]))


async def read_frame(reader: asyncio.StreamReader):
    """Read one complete frame, leaving coalesced frames in the stream."""
    head = await reader.readexactly(len(BEGIN))
    if head != BEGIN:
        raise ProtocolError("Unsupported version or header.")
    for _ in range(6):
        head += await reader.readexactly(1)
        if head.endswith(SOH):
            return head + await reader.readexactly(length(head) + 7)
    raise ProtocolError("Missing length delimiter.")
