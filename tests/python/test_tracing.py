"""Exercise real OTLP bytes on a disposable loopback receiver and check the Prometheus contract."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

try:
    from fastapi.testclient import TestClient
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    import opentelemetry.sdk.trace
    from prometheus_client.parser import text_string_to_metric_families
except (ImportError, RuntimeError) as exc:
    if os.getenv("EDGE_REQUIRE_OTEL"):
        raise
    raise unittest.SkipTest("Install the optional observability test dependencies") from exc

from edgedesk.operations import observability
from edgedesk.operations.tracing import Traces
from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.web.paper_api import create_app


class TraceTests(unittest.TestCase):
    def test_real_http_export_database_handoff_and_redaction(self):
        received = []

        class Sink(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Sink))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)
        root = self.enterContext(TemporaryDirectory())
        book = PaperStore(database_engine(Path(root)/"store.sqlite3"))
        endpoint = f"http://127.0.0.1:{server.server_port}/v1/traces"
        app = create_app(store=book, run_dashboard=False, run_risk_worker=False, run_outbox_worker=False,
                         run_close_worker=False, run_experiment_worker=False, otlp_endpoint=endpoint)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            csrf = client.get("/api/v1/paper").json()["csrf"]
            key = "never_export_this_key"
            response = client.post("/api/v1/paper/order?query=private_marker",
                headers={"Idempotency-Key":key, "X-Edge-CSRF":csrf, "X-Trace-Id":"a"*32,
                         "traceparent":"00-"+"1"*32+"-"+"2"*16+"-01"},
                json=dict(symbol="INFY", side="BUY", kind="MARKET", qty=1))
            self.assertEqual(response.status_code, 200)
            trace = response.headers["X-Trace-Id"]
            self.assertNotIn(trace, ("a"*32, "1"*32))
            queue = app.state.outbox
            self.assertEqual(len(queue.list_events(trace_id=trace)["items"]), 1)
            self.assertTrue(queue.process_one())
            self.assertTrue(queue.process_one())
            self.assertTrue(app.state.telemetry.traces.provider.force_flush())
            overview = client.get("/api/v1/ops/overview").json()
            self.assertGreater(overview["diagnostics"]["tracing"]["exported"], 0)
            raw = client.get("/api/v1/ops/metrics").text
            samples = {s.name for f in text_string_to_metric_families(raw) for s in f.samples}
            self.assertTrue({"edge_otel_enabled", "edge_otel_spans_exported_total",
                             "edge_surveillance_backlog","edge_backup_verified"}.issubset(samples))
            self.assertNotIn(trace, raw)
            self.assertNotIn("parent_span", str(queue.list_events()))
        self.assertIsNone(app.state.telemetry.traces.provider)
        spans = {}
        for path, data in received:
            self.assertEqual(path, "/v1/traces")
            for private in (key, csrf, "private_marker", "INFY", "personal", "SELECT ", "INSERT "):
                self.assertNotIn(private.encode(), data)
            batch = ExportTraceServiceRequest.FromString(data)
            for resource in batch.resource_spans:
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        if span.trace_id.hex() == trace:
                            spans[span.span_id] = span
        delivery = next(s for s in spans.values() if s.name == "outbox.deliver")
        producer = spans[delivery.parent_span_id]
        self.assertEqual(producer.name,"db.transaction")
        request = spans[producer.parent_span_id]
        self.assertEqual(request.name,"POST /api/v1/paper/order")
        self.assertFalse(request.parent_span_id)
        self.assertGreaterEqual(sum(s.parent_span_id == delivery.span_id for s in spans.values()), 2)

    def test_export_errors_do_not_escape_or_leak_messages(self):
        seen = []

        class Broken:
            def export(self, spans):
                seen.extend(spans)
                raise RuntimeError("private network error")

            def shutdown(self):
                pass

        traces = Traces()
        traces.start(exporter=Broken())
        try:
            with self.assertRaises(ValueError), traces.request():
                raise ValueError("sensitive details")
            traces.provider.force_flush()
            self.assertEqual(traces.status(), dict(enabled=True, exported=0, failed=1))
            self.assertEqual(len(seen), 1)
            self.assertFalse(seen[0].events)
            self.assertIsNone(seen[0].status.description)
            self.assertIsNone(observability.trace_id())
        finally:
            traces.close()

    def test_export_endpoint_is_explicit_and_local(self):
        for endpoint in ("http://example.com:4318/v1/traces","http://127.0.0.1:66000/v1/traces",
                         "http://127.0.0.1:4318/v1/traces?x=1"):
            with self.assertRaises(ValueError):
                Traces().start(endpoint)
