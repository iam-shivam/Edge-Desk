"""Disposable databases and paired, read-only plans for the dashboard's hot queries."""
from contextlib import contextmanager
import gc
from math import ceil
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, create_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from edgedesk.operations.outbox import recent_deliveries
from edgedesk.paths import ROOT
from edgedesk.trading.intelligence_store import case_page
from edgedesk.trading.paper_store import database_engine, transaction


@contextmanager
def sandbox(backend):
    """No fallback to the user's book. The only DDL target is our fresh file/schema."""
    if backend == "sqlite":
        with TemporaryDirectory(prefix="edge-bench-") as folder:
            engine = database_engine(Path(folder) / "load.sqlite3")
            try:
                yield engine
            finally:
                engine.dispose()
                if os.name == "nt":
                    gc.collect()
        return
    if (backend != "postgresql" or os.getenv("EDGE_TEST_PG") != "1"
            or os.getenv("EDGE_PG_HOST") not in ("localhost", "127.0.0.1", "::1")
            or not os.getenv("EDGE_PG_DATABASE")):
        raise ValueError("PostgreSQL needs EDGE_TEST_PG=1 and an explicit local test host and database.")
    admin = database_engine()
    schema = "edge_bench_" + uuid4().hex
    try:
        with admin.begin() as db:
            db.execute(CreateSchema(schema))
        try:
            engine = create_engine(admin.url, pool_pre_ping=True, hide_parameters=True,
                                   connect_args={"connect_timeout": 6, "options": "-csearch_path=" + schema})
            try:
                with engine.connect() as db:
                    if db.exec_driver_sql("SELECT current_schema()").scalar_one() != schema:
                        raise RuntimeError("The test schema could not be isolated.")
                yield engine
            finally:
                engine.dispose()
        finally:
            with admin.begin() as db:
                db.execute(DropSchema(schema, cascade=True))
    finally:
        admin.dispose()


def _upgrade(engine, version):
    cfg = Config(str(ROOT / "alembic.ini"))
    with transaction(engine) as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, version)


def _fixture(engine, rows):
    """Synthetic read fixtures only. Never put these records in an API load account."""
    metadata = MetaData()
    with transaction(engine) as db:
        accounts, cases, events = [
            Table("edge_" + name, metadata, autoload_with=db, resolve_fks=False)
            for name in ("paper_accounts", "surveillance_cases", "outbox_events")]
        stamp = "2026-02-02T12:00:00+05:30"
        db.execute(accounts.insert(), [dict(account=a, revision=rows, updated=stamp, snapshot={})
                                       for a in ("bench", "other")])
        for start in range(0, rows, 500):
            signals, history = [], []
            for i in range(start, min(rows, start + 500)):
                account = "other" if i % 7 == 0 else "bench"
                # Ties, missing acknowledgements, different tenants and sparse escalations.
                signals.append(dict(account=account, id=f"{i:032x}", revision=i // 3, at=stamp,
                                    rule="SIZE", score=70, symbol="INFY", evidence={"sample": i},
                                    status="ESCALATED" if i % 37 == 0 else "OPEN", version=0))
                sent = i % 19 != 0
                history.append(dict(account=account, event_id=f"{i:032x}", kind="paper.tick",
                                    ref=str(i), payload={}, fingerprint="0"*64, created=i * .25,
                                    first_delivered=i // 4 + 1 if sent else None,
                                    status="delivered" if sent else "dead"))
            db.execute(cases.insert(), signals)
            db.execute(events.insert(), history)
    return cases, events


def distribution(values):
    """Nearest rank. Each request contributes once, including failed requests."""
    ordered = sorted(values)
    return {f"p{p}_ms": round(ordered[ceil(len(ordered)*p/100) - 1], 4) for p in (50, 95, 99)}


def _measure(engine, statements, repeats):
    results, payloads = {}, {}
    with transaction(engine) as db:
        for name in ("edge_surveillance_cases", "edge_outbox_events"):
            db.exec_driver_sql("ANALYZE " + name)
        for name, stmt in statements.items():
            # Only constant fixture values. Do not log customer SQL, parameters or rows.
            sql = str(stmt.compile(db, compile_kwargs={"literal_binds": True}))
            prefix = "EXPLAIN QUERY PLAN " if engine.dialect.name == "sqlite" else "EXPLAIN "
            plan = [row[-1] for row in db.exec_driver_sql(prefix + sql)]
            payloads[name] = db.execute(stmt).all()  # warm the compiled statement and pages
            times = []
            for _ in range(repeats):
                start = perf_counter_ns()
                data = db.execute(stmt).all()
                times.append((perf_counter_ns() - start) / 1e6)
                if data != payloads[name]:
                    raise RuntimeError("Unstable result ordering during query benchmark.")
            results[name] = dict(plan=plan, **distribution(times))
    return results, payloads


def compare(backend, rows, repeats=15):
    if not 100 <= rows <= 100_000 or not 3 <= repeats <= 100:
        raise ValueError("Use 100–100000 rows per table and 3–100 samples per query.")
    with sandbox(backend) as engine:
        _upgrade(engine, "0019_surveillance")
        cases, events = _fixture(engine, rows)
        queries = {"case_page": case_page(cases, "bench"),
                   "recent_deliveries": recent_deliveries(events, "bench")}
        before, expected = _measure(engine, queries, repeats)
        start = perf_counter_ns()
        _upgrade(engine, "0020_dashboard_reads")
        migration_ms = (perf_counter_ns()-start)/1e6
        after, actual = _measure(engine, queries, repeats)
        if expected != actual or any(not data for data in expected.values()):
            raise RuntimeError("Migration changed records, ordering or returned an empty comparison.")
        return dict(rows=rows, samples=repeats, migration_ms=round(migration_ms, 2),
                    comparisons=[dict(query=name, before=before[name], after=after[name],
                                      matches=True, returned=len(actual[name])) for name in queries])
