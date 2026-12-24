"""Operational drill checks. The CLI also exercises an abrupt process exit."""
import os
import unittest
from unittest.mock import patch

try:
    import alembic
    import argon2
    import jwt
    import sqlalchemy
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install Paper Desk requirements for the operations drill") from exc

from edgedesk.diagnostics import check_operations as drill


class OperationsDemoTests(unittest.TestCase):
    def test_bounds_and_nearest_rank(self):
        for args in ((-1, 1), (101, 2), (2, 0), (2, 9), (True, 1), (1, False)):
            with self.assertRaises(ValueError):
                drill.run(*args)
        self.assertEqual(drill._timings([.004, .002, .001, .003]), {"p50_ms":2., "p95_ms":4.})

    def test_committed_projection_without_ack_can_be_recovered_offline(self):
        paths = []

        def abandon(path, epoch, event_id):
            # Reproduce the committed DB state without spawning a process in discovery.
            paths.append(path)
            engine = drill.database_engine(path)
            try:
                self.assertEqual(engine.dialect.name, "sqlite")
                box = drill._consumer(engine, epoch)
                claim = box.claim()
                self.assertEqual(claim.event_id, event_id)
                self.assertTrue(box.project(claim))
            finally:
                engine.dispose()

        # A stray PostgreSQL configuration must never select a real database.
        with patch.dict(os.environ, {"EDGE_PG_HOST":"unused", "EDGE_PG_PASSWORD":""}), \
                patch.object(drill, "_interrupt", side_effect=abandon):
            result = drill.run(requests=4, concurrency=2)
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0].exists())
        self.assertEqual(result["adjustment"], 50_000)
        self.assertEqual((result["recoveries"], result["duplicates"]), (1, 2))
        timings = result["benchmark"]
        self.assertEqual((timings["requests"], timings["concurrency"]), (4, 2))
        self.assertGreater(timings["elapsed"], 0)
        self.assertAlmostEqual(timings["throughput"] * timings["elapsed"], 4)
        for stage in ("submit", "consume"):
            self.assertGreaterEqual(timings[stage]["p95_ms"], timings[stage]["p50_ms"])


if __name__ == "__main__":
    unittest.main()
