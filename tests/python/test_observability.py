"""Verify telemetry windows, context isolation, redaction and bounded storage."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from types import SimpleNamespace
import unittest

from edgedesk.operations.observability import (Telemetry, trace_id, actor, set_actor, span, MAX_RECENT,
                           MAX_ROUTES, MAX_SAMPLES, ROUTE_SAMPLES)


def fake_request(template="/api/studies/{run_id}", method="GET"):
    return SimpleNamespace(method=method, state=SimpleNamespace(),
        scope={"route":SimpleNamespace(path_format=template), "path":"/private/example"})


def reply(status=200):
    return SimpleNamespace(headers={}, status_code=status)


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.
        self.monitor = Telemetry(clock=lambda:self.clock, wall=lambda:1700000000 + self.clock)

    def test_empty_timing_status_classes_and_bucket_rollover(self):
        start = self.monitor.snapshot()
        self.assertEqual(start["requests"], 0)
        self.assertIsNone(start["p95_ms"])
        self.assertEqual(len(start["series"]), 12)

        async def run():
            for duration, status in ((.001, 200), (.01, 302), (.05, 401), (.5, 503)):
                async def handle(request):
                    self.clock += duration
                    return reply(status)
                await self.monitor.middleware(fake_request(), handle)
        asyncio.run(run())
        self.clock = 10
        data = self.monitor.snapshot()
        self.assertEqual(data["statuses"], {"1xx":0, "2xx":1, "3xx":1, "4xx":1, "5xx":1})
        self.assertEqual((data["rejected"], data["errors"], data["error_pct"]), (1,1,25.))
        self.assertEqual(data["rps"], .4)
        self.assertEqual((data["p50_ms"], data["p95_ms"], data["p99_ms"]), (10,500,500))
        self.assertEqual(data["series"][-3]["requests"], 4)
        self.assertEqual(data["routes"][0]["last_status"], 503)
        self.assertEqual(data["recent"][0]["latency_ms"], 500.)
        data["recent"][0]["status"] = 201
        self.clock = 60.
        expired = self.monitor.snapshot()
        self.assertEqual(expired["window_requests"], 0)
        self.assertEqual(expired["requests"], 4)
        self.assertEqual(expired["window_errors"], 0)
        self.assertEqual(expired["recent"][0]["status"], 503)
        self.assertIsNone(expired["routes"][0]["p95_ms"])

    def test_unhandled_failure_restores_trace_and_actor(self):
        async def broken(request):
            self.assertIsNone(actor())
            self.assertNotEqual(trace_id(), outer)
            self.assertEqual(trace_id(), request.state.trace_id)
            set_actor("private_actor")
            raise RuntimeError("private_exception")

        with span() as outer:
            set_actor("parent")
            with self.assertRaises(RuntimeError):
                asyncio.run(self.monitor.middleware(fake_request(), broken))
            self.assertEqual(trace_id(), outer)
            self.assertEqual(actor(), "parent")
        self.assertIsNone(trace_id())
        self.assertIsNone(actor())
        result = self.monitor.snapshot()
        self.assertEqual((result["errors"], result["in_flight"]), (1,0))
        self.assertNotIn("private", json.dumps(result))

    def test_parallel_contexts_and_snapshots(self):
        async def run():
            barrier = asyncio.Barrier(8)

            async def request(i):
                async def handle(req):
                    self.assertIsNone(actor())
                    set_actor(f"person_{i}")
                    await barrier.wait()
                    context = await asyncio.to_thread(lambda:(trace_id(), actor()))
                    self.assertEqual(context, (req.state.trace_id, f"person_{i}"))
                    return reply()

                response = await self.monitor.middleware(fake_request(), handle)
                self.assertIsNone(trace_id())
                self.assertIsNone(actor())
                return response.headers["X-Trace-Id"]

            return await asyncio.gather(*(request(i) for i in range(8)))

        with ThreadPoolExecutor(2) as pool:
            traces = [t for job in pool.map(lambda _:asyncio.run(run()), range(2)) for t in job]
        self.assertEqual(len(set(traces)), 16)
        data = self.monitor.snapshot()
        self.assertGreaterEqual(data["peak_in_flight"], 8)
        self.assertEqual((data["requests"], data["in_flight"]), (16,0))
        self.assertNotIn("person_", json.dumps(data))

    def test_bounded_routes_samples_and_exact_aggregates(self):
        async def run():
            async def ok(_):
                return reply()
            for i in range(MAX_ROUTES+40):
                await self.monitor.middleware(fake_request(f"/api/sample{i}"), ok)
            for _ in range(MAX_SAMPLES+1):
                await self.monitor.middleware(fake_request("/api/sample0"), ok)

        asyncio.run(run())
        data = self.monitor.snapshot()
        self.assertEqual(len(data["recent"]), MAX_RECENT)
        self.assertEqual(len(data["routes"]), MAX_ROUTES)
        self.assertEqual(data["sample_count"], MAX_SAMPLES)
        self.assertEqual(data["routes"][0]["sample_count"], ROUTE_SAMPLES)
        self.assertEqual(data["window_requests"], MAX_ROUTES+40+MAX_SAMPLES+1)
        self.assertEqual(sum(i["requests"] for i in data["series"]), data["requests"])
        self.assertEqual(sum(i["requests"] for i in data["routes"]), data["requests"])

    def test_histogram_and_restricted_outbox_fields(self):
        async def run():
            async def handle(request):
                self.clock += .125
                return reply(201)
            await self.monitor.middleware(fake_request("/submit", "POST"), handle)
            await self.monitor.middleware(fake_request('bad"\nprivate', "private"), handle)

        asyncio.run(run())
        metrics = self.monitor.prometheus({"total":5, "pending":1, "worker_alive":True, "indexed":4,
            "duplicates":0, "delivery_p95_ms":25.3, "last_error":"private", "queued":float("inf"),
            "retry":-2, "dead":"private"})
        self.assertNotIn("private", metrics)
        self.assertNotIn("private", json.dumps(self.monitor.snapshot()))
        self.assertNotIn("edge_outbox_queued", metrics)
        self.assertNotIn("edge_outbox_retry", metrics)
        self.assertIn("edge_outbox_total 5\n", metrics)
        self.assertIn("edge_outbox_worker_alive 1\n", metrics)
        self.assertIn("edge_outbox_delivery_p95_ms 25.3\n", metrics)
        labels = 'method="POST",route="/submit"'
        self.assertIn('edge_http_requests_total{'+labels+',status="2xx"} 1\n', metrics)
        name = "edge_http_request_duration_seconds"
        self.assertIn(name+'_bucket{'+labels+',le="0.1"} 0\n', metrics)
        self.assertIn(name+'_bucket{'+labels+',le="0.25"} 1\n', metrics)
        self.assertIn(name+'_bucket{'+labels+',le="+Inf"} 1\n', metrics)
        self.assertIn(name+'_sum{'+labels+'} 0.125\n', metrics)
        self.assertIn(name+'_count{'+labels+'} 1\n', metrics)


class TelemetryApiTests(unittest.TestCase):
    def test_real_fastapi_templates_no_request_content_and_trace_propagation(self):
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
        except (ImportError, RuntimeError):
            if os.getenv("EDGE_REQUIRE_API"):
                raise
            self.skipTest("Install requirements-test.txt for the FastAPI integration check")

        api, monitor = FastAPI(), Telemetry()

        @api.middleware("http")
        async def staff(request, call_next):
            set_actor("private_username")
            return await call_next(request)

        api.middleware("http")(monitor.middleware)

        @api.post("/api/sample/{item}")
        def example(item:str):
            return {"trace":trace_id(), "actor":actor()}

        with TestClient(api) as client:
            response = client.post("/api/sample/private_item?token=private_key",
                headers={"X-Trace-Id":"a"*32, "Authorization":"private_header"}, json={"private_body":1})
            self.assertEqual(response.status_code, 200)
            current = response.headers["X-Trace-Id"]
            self.assertRegex(current, r"^[0-9a-f]{32}$")
            self.assertNotEqual(current, "a"*32)
            self.assertEqual(response.json(), {"trace":current, "actor":"private_username"})
            self.assertEqual(client.get("/private_unknown").status_code, 404)
        data = monitor.snapshot()
        self.assertEqual(data["recent"][1]["route"], "/api/sample/{item}")
        self.assertEqual(data["recent"][0]["route"], "unmatched")
        self.assertEqual(data["recent"][1]["trace_id"], current)
        self.assertNotIn(current, monitor.prometheus())
        self.assertNotIn("private_", json.dumps(data) + monitor.prometheus())


if __name__ == "__main__":
    unittest.main()
