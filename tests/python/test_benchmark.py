"""Regression checks use disposable SQLite or the explicitly selected CI PostgreSQL server."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

try:
    import httpx
    import fastapi
    import sqlalchemy
    import alembic
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API") or os.getenv("EDGE_TEST_PG"):
        raise
    raise unittest.SkipTest("Install requirements-test.txt to exercise paper benchmarks") from exc

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from edgedesk.diagnostics import benchmark as bench, benchmark_db as plans
from edgedesk.paths import ROOT
from edgedesk.trading.intelligence_store import case_page
from edgedesk.trading.paper_store import transaction


class MetricsTests(unittest.TestCase):
    def test_queued_writer_leaves_pool_free_and_rollback_releases_slot(self):
        entered = Event()
        with plans.sandbox("sqlite") as engine, ThreadPoolExecutor(1) as workers:
            def submit():
                entered.set()
                with transaction(engine) as db:
                    db.exec_driver_sql("INSERT INTO sample VALUES (2)")
            with transaction(engine) as db:
                db.exec_driver_sql("CREATE TABLE sample (id INT)")
            with self.assertRaisesRegex(ValueError, "rollback"):
                with transaction(engine) as db:
                    db.exec_driver_sql("INSERT INTO sample VALUES (1)")
                    next_write = workers.submit(submit)
                    self.assertTrue(entered.wait(5))
                    with transaction(engine, False) as reader:
                        self.assertEqual(reader.exec_driver_sql("SELECT count(*) FROM sample").scalar(), 0)
                        self.assertEqual(engine.pool.checkedout(), 2)
                    raise ValueError("rollback")
            next_write.result(timeout=10)
            with transaction(engine, False) as db:
                self.assertEqual(db.exec_driver_sql("SELECT * FROM sample").all(), [(2,)])

    def test_nearest_rank_and_failures_are_counted(self):
        rows = [dict(status="200", ms=i, calls=2, sql_ms=.25) for i in range(1, 101)]
        rows[-1]["status"] = "500"
        summary = bench.summarize(rows[::-1])
        self.assertEqual([summary[k] for k in ("p50_ms", "p95_ms", "p99_ms", "errors")], [50,95,99,1])
        self.assertEqual(summary["statuses"], {"200":99,"500":1})
        self.assertEqual(summary["sql_per_request"], 2)
        result = dict(summary, checks={"ledger":False, "outbox":True}, rps=4.5)
        self.assertEqual(bench.failures(result, 94, 5), ["ledger","requests","p95","throughput"])
        self.assertEqual(bench.failures(dict(result, errors=0, checks={"ledger":True}), 95, 4.5), [])

    def test_invalid_limits_rejected_before_database_setup(self):
        with patch.object(bench, "compare", side_effect=AssertionError):
            for params in ({"clients":[0]}, {"clients":[2,2]}, {"clients":[33]}, {"requests":10_000},
                           {"requests":1}, {"profile":"custom"}, {"backend":"remote"},
                           {"min_rps":0}, {"max_p95_ms":float("nan")}, {"warmup":-1}):
                with self.subTest(params=params), self.assertRaises(ValueError):
                    bench.run(**params)

    def test_postgres_requires_explicit_test_opt_in(self):
        for host, enabled in (("127.0.0.1","0"), ("example.com","1"), ("","1")):
            with patch.dict(os.environ, EDGE_PG_HOST=host, EDGE_PG_DATABASE="example", EDGE_TEST_PG=enabled):
                with patch.object(plans, "database_engine", side_effect=AssertionError):
                    with self.assertRaises(ValueError), plans.sandbox("postgresql"):
                        self.fail("Unreachable")

    def test_error_and_budget_failures_return_nonzero_and_keep_json(self):
        failed = dict(backend="sqlite", profile="mixed", stages=[
            dict(clients=3, requests=12, rps=1, p50_ms=2, p95_ms=5, p99_ms=7, errors=0, failures=["p95"])],
            database={"comparisons":[]}, passed=False)
        with TemporaryDirectory() as folder, patch.object(bench, "run", return_value=failed), patch("builtins.print"):
            path = Path(folder) / "run.json"
            self.assertEqual(bench.main(["--output", str(path)]), 1)
            self.assertEqual(json.loads(path.read_text()), failed)
            with self.assertRaises(SystemExit), patch("sys.stderr"):
                bench.main(["--output", str(path)])

    def test_failed_and_invalid_responses_never_expose_body(self):
        for code, body in ((503, {"detail":"hidden"}), (200, {"detail":"private"})):
            async def exercise():
                transport = httpx.MockTransport(lambda _: httpx.Response(code, json=body))
                async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
                    return await bench.request(client, "portfolio", "sample", 0)
            result = asyncio.run(exercise())
            self.assertNotEqual(result["status"], "200")
            self.assertNotIn("detail", json.dumps(result))


class DatabaseTests(unittest.TestCase):
    backend = "postgresql" if os.getenv("EDGE_TEST_PG") == "1" else "sqlite"

    def test_migration_keeps_ties_filters_and_scope_on_upgrade_and_downgrade(self):
        with plans.sandbox(self.backend) as engine:
            plans._upgrade(engine, "0019_surveillance")
            cases, _ = plans._fixture(engine, 1100)

            def read():
                with transaction(engine, False) as db:
                    return [db.execute(case_page(cases, "bench", status, offset)).mappings().all()
                            for status, offset in [(None,0), (None,25), ("ESCALATED",0)]]

            expected = read()
            self.assertTrue(all(row["account"] == "bench" for page in expected for row in page))
            self.assertTrue(expected[2] and all(row["status"] == "ESCALATED" for row in expected[2]))
            keys = [(-row["revision"], row["id"]) for page in expected[:2] for row in page]
            self.assertEqual(keys, sorted(set(keys)))
            plans._upgrade(engine, "head")
            self.assertEqual(read(), expected)
            for table, index in (("edge_surveillance_cases", "ix_cases_recent"),
                                 ("edge_outbox_events", "ix_outbox_recent")):
                self.assertIn(index, [i["name"] for i in inspect(engine).get_indexes(table)])
            with transaction(engine) as db:
                cfg = Config(str(ROOT / "alembic.ini"))
                cfg.attributes["connection"] = db
                command.downgrade(cfg, "0019_surveillance")
            self.assertEqual(read(), expected)
            self.assertNotIn("ix_cases_recent", [i["name"] for i in inspect(engine).get_indexes(cases.name)])

    def test_mixed_load_and_query_plans(self):
        with patch.dict(os.environ, EDGE_REDIS_URL="unusable"):
            report = bench.run(backend=self.backend, requests=15, warmup=5, clients=[3], rows=1200)
        self.assertTrue(report["passed"], report)
        stage = report["stages"][0]
        self.assertEqual(stage["statuses"], {"200":15})
        self.assertTrue(all(r["requests"] == 3 and r["sql_per_request"] > 0
                            for r in stage["routes"].values()))
        self.assertEqual(stage["errors"], 0)
        self.assertEqual(set(stage["checks"]), {"cash","idempotency","ledger","outbox","surveillance","writes"})
        self.assertTrue(all(stage["checks"].values()))
        self.assertGreater(stage["rps"], 0)
        self.assertEqual([q["returned"] for q in report["database"]["comparisons"]], [25,100])
        for q in report["database"]["comparisons"]:
            self.assertTrue(q["matches"] and q["before"]["plan"] and q["after"]["plan"])
            if self.backend == "sqlite":
                self.assertNotIn("TEMP B-TREE", str(q["after"]["plan"]))
        for key in ("csrf", "Idempotency-Key", "password", "payload"):
            self.assertNotIn(key, json.dumps(report))
