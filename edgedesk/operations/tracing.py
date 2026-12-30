"""Opt-in OTLP/HTTP. No process-global provider, HTTP headers or database contents."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import re
from threading import Lock

_ACTIVE = ContextVar("edge_tracer", default=None)


def parent_span(trace_id):
    bridge = _ACTIVE.get()
    if bridge:
        context = bridge.api.get_current_span().get_span_context()
        if context.is_valid and format(context.trace_id, "032x") == trace_id:
            return format(context.span_id, "016x")
    return None


def database(system, write):
    bridge = _ACTIVE.get()
    if not bridge:
        return nullcontext()
    return bridge.operation("db.transaction", attributes={
        "db.system.name": system, "edge.db.mode": "write" if write else "read"})


class _Export:
    """Account for a batch once. Export failures stay outside financial transactions."""
    def __init__(self, delegate, trace):
        self.delegate, self.trace = delegate, trace

    def export(self, spans):
        from opentelemetry.sdk.trace.export import SpanExportResult
        try:
            result = self.delegate.export(spans)
        except Exception:
            result = SpanExportResult.FAILURE
        with self.trace.lock:
            if result == SpanExportResult.SUCCESS:
                self.trace.exported += len(spans)
            else:
                self.trace.failed += len(spans)
        return result

    def shutdown(self):
        self.delegate.shutdown()


class Traces:
    def __init__(self):
        self.provider = None
        self.lock = Lock()
        self.exported = self.failed = 0

    def start(self, endpoint="", exporter=None):
        if not endpoint and exporter is None:
            return
        if endpoint:
            match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1/traces", endpoint)
            if not match or int(match[1]) > 65535:
                raise ValueError("Use a local OTLP URL like http://127.0.0.1:4318/v1/traces.")
        try:
            from opentelemetry import trace
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
            if exporter is None:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
                from requests import Session
                session = Session()
                session.trust_env = False
                session.max_redirects = 0
                exporter = OTLPSpanExporter(endpoint=endpoint, timeout=2, session=session)
        except ImportError as exc:
            raise RuntimeError("Install requirements-observability.txt to enable OTLP.") from exc
        self.api = trace
        self.provider = TracerProvider(resource=Resource({"service.name":"edge-desk-paper"}),
                                       shutdown_on_exit=False)
        self.provider.add_span_processor(BatchSpanProcessor(
            _Export(exporter, self), max_queue_size=2048, max_export_batch_size=256,
            schedule_delay_millis=1000))
        self.tracer = self.provider.get_tracer("edgedesk.paper")

    def close(self):
        if self.provider:
            self.provider.shutdown()
            self.provider = None

    def status(self):
        with self.lock:
            return dict(enabled=self.provider is not None, exported=self.exported, failed=self.failed)

    @contextmanager
    def operation(self, name, *, kind=None, context=None, attributes=None):
        if not self.provider:
            yield None
            return
        with self.tracer.start_as_current_span(
                name, kind=kind or self.api.SpanKind.INTERNAL, context=context,
                attributes=attributes, record_exception=False, set_status_on_exception=False) as span:
            marker = _ACTIVE.set(self)
            try:
                yield span
            except BaseException:
                span.set_status(self.api.StatusCode.ERROR)
                raise
            finally:
                _ACTIVE.reset(marker)

    def request(self):
        if not self.provider:
            return nullcontext()
        from opentelemetry.context import Context
        # A local request always starts a fresh trace. Ignore user-supplied trace IDs.
        return self.operation("HTTP", kind=self.api.SpanKind.SERVER, context=Context())

    def response(self, span, key, status):
        if span is not None:
            method, route = key
            span.update_name(method + " " + route)
            span.set_attributes({"http.request.method": method, "http.route": route,
                                 "http.response.status_code": status})
            if status >= 500:
                span.set_status(self.api.StatusCode.ERROR)

    def consume(self, claim):
        if not self.provider:
            return nullcontext()
        from opentelemetry.context import Context
        context = Context()
        if (re.fullmatch("[0-9a-f]{32}", claim.trace_id or "") and
                re.fullmatch("[0-9a-f]{16}", claim.parent_span or "")):
            parent = self.api.SpanContext(trace_id=int(claim.trace_id, 16),
                                          span_id=int(claim.parent_span, 16), is_remote=True,
                                          trace_flags=self.api.TraceFlags(self.api.TraceFlags.SAMPLED))
            if parent.is_valid:
                context = self.api.set_span_in_context(self.api.NonRecordingSpan(parent), context)
        return self.operation("outbox.deliver", kind=self.api.SpanKind.CONSUMER, context=context,
                              attributes={"edge.delivery.attempt": claim.attempts})
