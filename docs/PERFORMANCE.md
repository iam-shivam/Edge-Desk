# Load testing and database performance

Phase 3J.1 measures the paper FastAPI application under concurrent requests. Phase 3J.2 compares two dashboard reads against the same rows on either side of migration 0020. Everything runs locally with the test dependencies. Docker, Redis, broker access and a running web server are optional.

## Try the dashboard

Open [System health in the offline sample](../Sample.html#health) or start PaperDesk.cmd and choose [System health](http://127.0.0.1:8787/#health). Under **Load benchmarks**, choose **Open report**. Select the [SQLite example](../examples/benchmark.example.json) or [PostgreSQL example](../examples/benchmark.postgresql.json). Choose a client count to find the slowest route. Expand either query plan to compare the database operations. A report stays in that browser view. The dashboard accepts a local JSON file up to 256 KiB and never starts a workload.

The existing live traffic graphs cover recent requests to your server. The benchmark panel always describes the imported run.

## Run from the repository root

Use Python 3.11 or later in a virtual environment. The runner uses the HTTPX dependency already in the test requirements.

```sh
python -m pip install -r requirements-test.txt
python -B -m edgedesk.diagnostics.benchmark --output local/benchmark.json
```

Choose a new filename on subsequent runs. To focus on contention or make an automated run fail above a latency budget, use a profile and optional limits.

```sh
python -B -m edgedesk.diagnostics.benchmark --profile writes --clients 2 8 --requests 100 --warmup 10 --output local/writers.json
python -B -m edgedesk.diagnostics.benchmark --profile reads --clients 1 4 --requests 200 --rows 20000 --max-p95-ms 500 --min-rps 5 --output local/reads.json
```

The limits in the second command illustrate the syntax. Choose budgets after measuring a stable machine. CI checks the results, index migration, rollback and accounting invariants without enforcing host-specific timings. A complete run exits with status 1 on any request error, failed check or missed limit. The JSON is saved even if a budget fails. Setup, warm-up or query consistency failures stop the run. Bad options and existing output paths are rejected.

| Option | Default | Meaning |
| --- | --- | --- |
| `--clients` | 1 4 8 | Up to six different stages of 1–32 clients each |
| `--requests` | 120 | Total measured per stage, up to 5,000. Cover every client and route |
| `--warmup` | 10 | 0–200 untimed requests per stage |
| `--profile` | mixed | One simulated quote write followed by four reads in the request sequence. Reads and writes can overlap |
| `--rows` | 10,000 | 100–100,000 synthetic rows in each SQL fixture table, independent of the API stages |
| `--backend` | sqlite | Fresh temporary SQLite file per stage or a separate PostgreSQL test schema |
| `--min-rps`, `--max-p95-ms` | off | Optional positive limits applied to each stage |

## What each measurement covers

- **Reads** cycle through the paper portfolio, surveillance queue, event log and operations overview. **Writes** submit fictional INFY quote updates with distinct request keys. Each stage opens a new demo book, places one simulated market order before warm-up and retries the same order after measurement. Seed and retry calls are outside the timed workload.
- **Concurrency** uses a closed loop. Each client starts the next request after receiving its previous response. HTTPX calls the ASGI application in process. This exercises validation, middleware, thread dispatch, SQL, serialization and response transfer in memory. It omits TCP, TLS and network latency. A client count does not represent a count of independent accounts.
- **Latency** uses nearest-rank percentiles over individual measured calls, including errors. RPS is completed calls divided by elapsed wall time. CPU seconds cover the Python process and its worker threads. SQL calls include transaction setup and pragmas. SQL milliseconds cover completed cursor executions, excluding row conversion, acquiring connections and background worker queries.
- **Verification** checks that all intended writes committed, ledger replay matches stored state, surveillance replay matches saved cases, every event is delivered and indexed, projected cash matches paper cash and the repeated seed order is idempotent. Background delivery gets up to 60 seconds after load to finish. These checks are outside the timing window.
- **Isolation** uses demo inputs, a fixed paper clock, an in-memory event bus and a fresh database. The scanner, market feeds, background research and daily close are disabled. Simulated depth changes are paused. Delivery and surveillance continue. There is no user-specified HTTP target. The report contains summary statistics and plans for synthetic queries, with no credentials, order bodies or customer rows.

### PostgreSQL without Docker

Use an existing disposable local test database and a role allowed to create a schema. Set `EDGE_TEST_PG=1`, `EDGE_PG_HOST=127.0.0.1`, `EDGE_PG_DATABASE`, `EDGE_PG_USER` and `EDGE_PG_PASSWORD` privately in the shell. Set `EDGE_PG_PORT` if needed. Use a separate shell from your regular app. Run the following command and close the test shell afterwards.

```sh
python -B -m edgedesk.diagnostics.benchmark --backend postgresql --output local/pg.json
```

The runner creates a random schema per test, checks the connection's search path, and drops that schema on normal exit or handled exceptions. An abrupt process loss can leave a disposable schema behind. SQLite runs always use an explicit temporary filename, even if PostgreSQL settings exist.

## Database changes

Back up existing paper data before starting an upgraded app. The first launch adds two indexes in [migration 0020](../migrations/versions/0020_dashboard_reads.py). Allow time for the build on large books. The indexes require disk space and additional maintenance on writes. The migration's downgrade removes only the two new indexes.

| Change | Reason |
| --- | --- |
| `ix_cases_recent` on account, descending revision and case ID | The all-status inbox can read the first 25 reviews in deterministic order. The previous status index remains for filtered pages |
| `ix_outbox_recent` on account, first delivery, sequence and creation time | A reverse scan can read the latest 100 first acknowledgements. The partial index excludes unacknowledged events |
| Bounded policy reads | The inbox fetches the current approval. The model view reads the latest 20 changes and looks up older approvals as needed. Historical replay still reads all versions |
| SQLite writer serialization | Writers sharing a local engine wait before taking a connection from the pool. Reads bypass this gate. Other processes still coordinate through SQLite's immediate write transaction. PostgreSQL keeps its existing row locking |

The SQL comparison upgrades an isolated schema to 0019, populates two synthetic accounts, runs ANALYZE, records the plan and warms each query. It fetches the full page 15 times before and after applying 0020. The harness reuses the production query builders and rejects a change to row contents or order. The fixture includes tied revisions and delivery times. The script never downgrades an existing application database.

## Recorded examples

The two linked reports were measured on Windows with Python 3.11. Each used 120 mixed calls per stage after 10 warm-up calls, plus 10,000 rows per query fixture table.

| Storage | Clients | Requests/s | P95 ms | P99 ms | Errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| SQLite | 1 | 9.63 | 227.75 | 407.70 | 0 |
| SQLite | 4 | 20.59 | 552.09 | 862.07 | 0 |
| SQLite | 8 | 23.98 | 953.46 | 1,008.35 | 0 |
| PostgreSQL 16 | 1 | 25.06 | 95.37 | 140.04 | 0 |
| PostgreSQL 16 | 4 | 29.97 | 286.98 | 649.00 | 0 |
| PostgreSQL 16 | 8 | 30.42 | 637.83 | 743.66 | 0 |

| Median query time | SQLite 0019 | SQLite 0020 | PostgreSQL 0019 | PostgreSQL 0020 |
| --- | ---: | ---: | ---: | ---: |
| Surveillance inbox | 2.6919 ms | 0.1760 ms | 7.9338 ms | 2.4476 ms |
| Recent deliveries | 5.7642 ms | 0.1327 ms | 10.6757 ms | 1.6069 ms |

An earlier eight-client SQLite run returned two 503 responses on writes. The repeat with local write serialization completed all requests. The samples were taken under varying machine load. Repeat several times under similar conditions before estimating capacity. In particular, 24 samples per route provide a weak estimate of tail latency. A faster indexed query does not imply an equivalent improvement to the whole API.

## Regression checks

```sh
python -B -m unittest tests.python.test_benchmark tests.python.test_monitor tests.python.test_outbox
node tests/js/test_benchmark.cjs
node tests/js/test_reliability.cjs
```

See [operations](OPERATIONS.md) for the crash-recovery drill, direct store timings and service telemetry.
