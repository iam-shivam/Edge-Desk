"""Bounded, process-local HTTP metrics. No raw paths, payloads, headers or users.

Durations measure dispatch up to response headers, including middleware time.
Counters and histograms accumulate from startup. The dashboard uses the current
and previous 59 one-second buckets. Latencies are exact nearest ranks over the
latest bounded samples in that interval. Throughput counts every completion.
"""
from bisect import bisect_left
from collections import Counter, deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from math import ceil, isfinite
import re
import secrets
from threading import Lock
import time

from edgedesk.operations.tracing import Traces


CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
WINDOW = 60
STEP = 5
MAX_ROUTES = 128
MAX_RECENT = 64
MAX_SAMPLES = 4096
ROUTE_SAMPLES = 256
METHODS = frozenset(("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"))
CLASSES = ("1xx", "2xx", "3xx", "4xx", "5xx")
# Only trusted route templates are accepted. Never fall back to request.url.
_TEMPLATE = re.compile(r"/(?:[a-zA-Z0-9._/-]|\{[a-zA-Z_][a-zA-Z0-9_]*\})*")
BOUNDS = (.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30, 60)
OUTBOX = ("total", "queued", "pending", "running", "processing", "retry", "failed", "dead",
          "delivered", "published", "indexed", "duplicates", "oldest_seconds", "delivery_p95_ms",
          "worker_alive")
_TRACE = ContextVar("edge_trace", default=None)
_ACTOR = ContextVar("edge_actor", default=None)


def trace_id():
    return _TRACE.get()


def actor():
    return _ACTOR.get()


def set_actor(username):
    """Set only after authentication. HTTP metrics never read this value."""
    _ACTOR.set(username)


@contextmanager
def span(value=None):
    """Start an independent request or job. Restore the caller even on failure."""
    value = value or secrets.token_hex(16)
    trace = _TRACE.set(value)
    user = _ACTOR.set(None)
    try:
        yield value
    finally:
        _ACTOR.reset(user)
        _TRACE.reset(trace)


def _key(request):
    method = request.method if request.method in METHODS else "OTHER"
    template = getattr(request.scope.get("route"), "path_format", None)
    if not isinstance(template, str) or len(template) > 160 or not _TEMPLATE.fullmatch(template):
        template = "unmatched"
    return method, template


def _stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="milliseconds")


def _percentiles(samples, first):
    data = sorted(ms for second, ms in samples if second >= first)

    def quantile(q):
        return round(data[ceil(q*len(data))-1], 3) if data else None

    return dict(sample_count=len(data), p50_ms=quantile(.50), p95_ms=quantile(.95),
                p99_ms=quantile(.99), max_ms=quantile(1))


class _Route:
    def __init__(self):
        self.statuses = Counter()
        self.last_status = None
        self.samples = deque(maxlen=ROUTE_SAMPLES)
        self.histogram = [0] * (len(BOUNDS)+1)
        self.seconds = 0.

    def record(self, second, status, group, elapsed):
        self.statuses[group] += 1
        self.last_status = status
        self.seconds += elapsed
        self.histogram[bisect_left(BOUNDS, elapsed)] += 1
        self.samples.append((second, elapsed*1000))


class _Bucket:
    def __init__(self, second):
        self.second = second
        self.routes = Counter()
        self.totals = Counter()


class Telemetry:
    def __init__(self, *, clock=time.monotonic, wall=time.time):
        self._clock, self._wall = clock, wall
        self._started = clock()
        self._lock = Lock()
        self.traces = Traces()
        self._active = self._peak = 0
        self._statuses = Counter()
        self._routes = {}
        self._samples = deque(maxlen=MAX_SAMPLES)
        self._recent = deque(maxlen=MAX_RECENT)
        self._buckets = deque(maxlen=WINDOW)

    async def middleware(self, request, call_next):
        """Register as the outer HTTP middleware, including denied requests."""
        with self.traces.request() as server, span(
                format(server.get_span_context().trace_id, "032x") if server is not None else None) as trace:
            request.state.trace_id = trace
            start = self._clock()
            with self._lock:
                self._active += 1
                self._peak = max(self._peak, self._active)
            status = 500
            try:
                response = await call_next(request)
                status = response.status_code
                response.headers["X-Trace-Id"] = trace
                return response
            finally:
                key = _key(request)
                self._finish(key, trace, start, status)
                self.traces.response(server, key, status)

    def _finish(self, key, trace, start, status):
        with self._lock:
            self._active -= 1
            now = self._clock()
            second = int(now - self._started)
            elapsed = max(0., now-start)
            if not 100 <= status < 600:
                status = 500
            group = CLASSES[status//100-1]
            if key not in self._routes:
                # Reserve one slot for excess templates, regardless of HTTP verb.
                if len(self._routes) >= MAX_ROUTES-1:
                    key = ("OTHER", "overflow")
                if key not in self._routes:
                    self._routes[key] = _Route()
            self._routes[key].record(second, status, group, elapsed)
            self._statuses[group] += 1
            self._samples.append((second, elapsed*1000))
            self._recent.appendleft(dict(trace_id=trace, method=key[0], route=key[1],
                at=_stamp(self._wall()), status=status, latency_ms=round(elapsed*1000, 3)))
            if not self._buckets or self._buckets[-1].second != second:
                self._buckets.append(_Bucket(second))
            bucket = self._buckets[-1]
            bucket.routes[key] += 1
            bucket.totals["requests"] += 1
            if group == "5xx":
                bucket.totals["errors"] += 1
            elif group == "4xx":
                bucket.totals["rejected"] += 1

    def snapshot(self):
        """No live object references escape the lock. Recent traces span idle periods."""
        with self._lock:
            uptime = self._clock() - self._started
            first = int(uptime) + 1 - WINDOW
            start_at = self._wall() - uptime + first
            counts = Counter()
            groups = [Counter() for _ in range(WINDOW//STEP)]
            for bucket in self._buckets:
                if bucket.second >= first:
                    counts.update(bucket.routes)
                    groups[(bucket.second-first)//STEP].update(bucket.totals)
            series = [dict(at=_stamp(start_at+i*STEP), requests=g["requests"],
                           rejected=g["rejected"], errors=g["errors"]) for i,g in enumerate(groups)]
            routes = []
            for key, r in self._routes.items():
                routes.append(dict(method=key[0], route=key[1], requests=sum(r.statuses.values()),
                    rejected=r.statuses["4xx"], errors=r.statuses["5xx"], last_status=r.last_status,
                    window_requests=counts[key], **_percentiles(r.samples, first)))
            routes.sort(key=lambda row: (-row["window_requests"], -row["requests"], row["route"], row["method"]))
            current = sum(counts.values())
            errors = sum(row["errors"] for row in series)
            return dict(uptime_seconds=round(uptime, 3), requests=sum(self._statuses.values()),
                errors=self._statuses["5xx"], rejected=self._statuses["4xx"], in_flight=self._active,
                peak_in_flight=self._peak, statuses={k:self._statuses[k] for k in CLASSES},
                window_seconds=WINDOW, window_requests=current, window_errors=errors,
                window_rejected=sum(row["rejected"] for row in series),
                rps=round(current / min(WINDOW, max(1., uptime)), 3),
                error_pct=round(100*errors/current, 3) if current else 0.,
                routes=routes, recent=[row.copy() for row in self._recent], series=series,
                **_percentiles(self._samples, first))

    def prometheus(self, outbox=None, diagnostics=None):
        """Prometheus 0.0.4 text. Only known numeric outbox gauges are included."""
        with self._lock:
            uptime, active = self._clock() - self._started, self._active
            rows = [(key, route.statuses.copy(), tuple(route.histogram), route.seconds)
                    for key, route in self._routes.items()]
        lines = []

        def gauge(name, description, value):
            lines.extend((f"# HELP {name} {description}", f"# TYPE {name} gauge", f"{name} {value}"))

        gauge("edge_uptime_seconds", "Time since this telemetry instance started.", round(uptime, 6))
        gauge("edge_http_in_flight", "Requests still waiting for response headers.", active)
        lines.extend(("# HELP edge_http_requests_total Completed requests by status class.",
                      "# TYPE edge_http_requests_total counter"))
        for (method, route), counts, _, _ in rows:
            for group, count in sorted(counts.items()):
                lines.append(f'edge_http_requests_total{{method="{method}",route="{route}",status="{group}"}} {count}')
        name = "edge_http_request_duration_seconds"
        lines.extend((f"# HELP {name} Request dispatch duration through response headers.",
                      f"# TYPE {name} histogram"))
        for (method, route), _, histogram, duration in rows:
            labels = f'method="{method}",route="{route}"'
            cumulative = 0
            for bound, count in zip((*BOUNDS, "+Inf"), histogram, strict=True):
                cumulative += count
                lines.append(f'{name}_bucket{{{labels},le="{bound}"}} {cumulative}')
            lines.append(f"{name}_sum{{{labels}}} {duration:.9g}")
            lines.append(f"{name}_count{{{labels}}} {cumulative}")
        if outbox is not None:
            for key in OUTBOX:
                value = outbox.get(key)
                if type(value) is bool:
                    value = int(value)
                if type(value) in (float, int) and 0 <= value <= 1e100 and isfinite(value):
                    gauge("edge_outbox_"+key, "Outbox " + key.replace("_", " ") + ".", value)
        if diagnostics:
            if "recovery_phase" in diagnostics:
                gauge("edge_recovery_hold", "Paper recovery blocks new financial writes and delivery.",
                      int(diagnostics["recovery_phase"] != "OPEN"))
            tracing, backup, monitor = (diagnostics[k] for k in ("tracing", "backup", "surveillance"))
            gauge("edge_otel_enabled", "Local OTLP tracing configured.", int(tracing["enabled"]))
            for result in ("exported", "failed"):
                name = "edge_otel_spans_" + result + "_total"
                lines.extend((f"# HELP {name} Spans {result} by the OTLP exporter.",
                              f"# TYPE {name} counter", f"{name} {tracing[result]}"))
            gauge("edge_backup_verified", "Last verified backup receipt and files present.", int(backup["verified"]))
            if backup["verified"]:
                for key in ("age_seconds", "verify_seconds", "bytes"):
                    gauge("edge_backup_"+key, "Last backup "+key.replace("_", " ")+".", backup[key])
            for key in ("alive", "ready", "error", "backlog"):
                gauge("edge_surveillance_"+key, "Surveillance "+key+".", int(monitor[key]))
        return "\n".join(lines) + "\n"
