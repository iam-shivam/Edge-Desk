"""Single-worker event fan-out and an optional, bounded Redis Streams mirror.

One writer and one named consumer per account namespace. SQL remains the
authoritative paper ledger. No mirrored event can submit an order or a tick.
Redis group semantics: https://redis.io/docs/latest/commands/xreadgroup/
"""
from collections import deque
from itertools import islice
import json
import os
import re
from threading import Lock
from time import monotonic

GROUP, CONSUMER = "projection", "desk"
BATCH = 64


def _connect(url):
    # Delay optional imports and network I/O until the background pump runs.
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    return Redis.from_url(url, decode_responses=True, protocol=2, socket_timeout=.5,
                          socket_connect_timeout=.5, retry=Retry(NoBackoff(), 0))


def _channel(event):
    if not isinstance(event, dict) or not isinstance(event.get("key"), str) or not event["key"]:
        raise ValueError("Provide a stable event key.")
    if event.get("type") == "account":
        return "account"
    if event.get("type") == "quote" and isinstance(event.get("symbol"), str) and event["symbol"]:
        return "quote:" + event["symbol"]
    raise ValueError("Expected an account event or a quote with a symbol.")


class EventBus:
    """The cursor and deduplication window are process-local and bounded."""

    def __init__(self, namespace, url=None, capacity=512):
        if not re.fullmatch(r"[A-Za-z0-9:_-]{1,96}", namespace):
            raise ValueError("Invalid stream namespace.")
        if type(capacity) is not int or capacity < 1:
            raise ValueError("Expected a positive integer capacity.")
        self.capacity = capacity
        self._url = os.getenv("EDGE_REDIS_URL", "") if url is None else url
        self.stream = namespace + ":events"
        self.latest = namespace + ":latest"
        self._seen = namespace + ":seen"
        self._order = namespace + ":keys"
        self._gate, self._lock = Lock(), Lock()
        self._history, self._queue, self._keys = deque(), deque(), set()
        self._cursor = self._failures = self._retry_at = 0
        self._stats = dict(connected=False, duplicates=0, mirrored=0, processed=0,
                           dropped=0, errors=0, last_error="")
        self._client = None
        self._closed = False

    def publish(self, event):
        """Accept on the local path without waiting for Redis or a consumer."""
        _channel(event)
        # Store a private copy. Reject non-finite values before WebSocket delivery.
        item = json.loads(json.dumps(event, allow_nan=False))
        key = item["key"]
        with self._lock:
            if self._closed:
                return False
            if key in self._keys:
                self._stats["duplicates"] += 1
                return False
            if len(self._history) >= self.capacity:
                self._keys.remove(self._history.popleft()["key"])
            self._cursor += 1
            item["seq"] = self._cursor
            self._history.append(item)
            self._keys.add(key)
            if self._url:
                if len(self._queue) >= self.capacity:
                    self._queue.popleft()
                    self._stats["dropped"] += 1
                self._queue.append(item)
            return True

    def read(self, after=0):
        """On a gap return all retained events, including after a cursor reset."""
        if type(after) is not int or after < 0:
            raise ValueError("Expected a non-negative cursor.")
        with self._lock:
            cursor = self._cursor
            gap = not cursor - len(self._history) <= after <= cursor
            events = [e for e in self._history if gap or e["seq"] > after]
        return dict(events=json.loads(json.dumps(events)) if events else [], cursor=cursor, gap=gap)

    def status(self):
        with self._lock:
            return dict(self._stats, mode="redis" if self._url else "memory",
                        capacity=self.capacity, cursor=self._cursor, published=self._cursor,
                        queued=len(self._queue))

    def _open(self):
        self._client = _connect(self._url)
        from redis.exceptions import ResponseError
        try:
            self._client.xgroup_create(self.stream, GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if not str(exc).startswith("BUSYGROUP"):
                raise

    def _append(self):
        with self._lock:
            batch = list(islice(self._queue, BATCH))
        if not batch:
            return False
        # Store keys with XADD in one transaction. Retrying an ambiguous EXEC
        # response cannot duplicate entries within the bounded key window.
        with self._client.pipeline() as pipe:
            pipe.watch(self._seen)
            found = pipe.hmget(self._seen, [e["key"] for e in batch])
            fresh = [e for e, flag in zip(batch, found) if flag is None]
            if fresh:
                expired = pipe.lrange(self._order, self.capacity - len(fresh), -1)
                keys = [e["key"] for e in fresh]
                pipe.multi()
                for item in fresh:
                    pipe.xadd(self.stream, {"data": json.dumps(item, separators=(",", ":"))},
                              maxlen=self.capacity, approximate=False)
                pipe.lpush(self._order, *keys)
                pipe.ltrim(self._order, 0, self.capacity - 1)
                if expired:
                    pipe.hdel(self._seen, *expired)
                pipe.hset(self._seen, mapping=dict.fromkeys(keys, 1))
                pipe.execute()
        with self._lock:
            # Overflow may already have removed some items while Redis was busy.
            while self._queue and self._queue[0]["seq"] <= batch[-1]["seq"]:
                self._queue.popleft()
            self._stats["mirrored"] += len(fresh)
        return True

    def _consume(self, start):
        """Drain pending IDs before new ones. Reapplying the same HSET is safe."""
        result = self._client.xreadgroup(GROUP, CONSUMER, {self.stream: start}, count=BATCH)
        messages = result[0][1] if result else []
        if not messages:
            return False
        latest, invalid = {}, 0
        for _, fields in messages:
            try:
                raw = fields["data"]
                latest[_channel(json.loads(raw))] = raw
            except (KeyError, ValueError, TypeError):
                # A trimmed pending record has no body. Count and retire it.
                invalid += 1
        if latest:
            self._client.hset(self.latest, mapping=latest)
        self._client.xack(self.stream, GROUP, *(entry for entry, _ in messages))
        with self._lock:
            self._stats["processed"] += len(messages) - invalid
            self._stats["dropped"] += invalid
        return True

    def _disconnect(self):
        client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def pump(self):
        """One bounded pass on the application's background worker."""
        if not self._url or self._closed or not self._gate.acquire(blocking=False):
            return
        try:
            if self._closed or monotonic() < self._retry_at:
                return
            if self._client is None:
                self._open()
            # Recover a crashed consumer and any written but undelivered batch
            # before trimming the stream with newer messages.
            if not self._consume("0") and not self._consume(">") and self._append():
                self._consume(">")
            self._failures = 0
            with self._lock:
                self._stats.update(connected=True, last_error="")
        except Exception as exc:
            self._disconnect()
            self._failures += 1
            self._retry_at = monotonic() + min(30, 2 ** min(5, self._failures - 1))
            with self._lock:
                # Connection errors can contain a host, password or full URL.
                self._stats.update(connected=False, last_error=type(exc).__name__)
                self._stats["errors"] += 1
        finally:
            self._gate.release()

    def close(self):
        with self._lock:
            self._closed = True
        with self._gate:
            self._disconnect()
            with self._lock:
                self._stats["connected"] = False
