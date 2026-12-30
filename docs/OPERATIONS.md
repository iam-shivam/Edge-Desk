# Reliable financial events and monitoring

Phase 3F.3 adds a SQL outbox, an audit index and recovery controls. Phase 3F.4 adds request traces, queue and worker health, latency distributions and a local metrics endpoint. All examples use paper accounts.

## Start locally

Run **PaperDesk.cmd** for personal mode or **TeamDesk.cmd** for a separate [authenticated workspace](ACCESS.md). Both launch the FastAPI dashboard and its dispatcher. Python and SQLite are sufficient. The dispatcher reads and writes SQL directly. Docker, PostgreSQL, Redis, a broker login and monitoring services are all optional.

On an existing installation, stop the service and back up the database first. Migrations `0008_outbox` and `0009_event_history` create the queue and import existing journals. The import can take time on large books. It records the original business time and a new queue time, marks earlier entries as historical and preserves financial balances. Historical events have no historical HTTP timings. Sequence numbers describe publication order, not business chronology across different journals.

For a manual start in an activated Python 3.11+ virtual environment, run the following from the project directory.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

| Dashboard | What to inspect |
| --- | --- |
| [Event monitor](http://127.0.0.1:8787/#events) | Filter by kind, state or trace. Select an event, inspect its business and delivery times, then follow **Related events** to link a financial posting to the review decision. |
| [Recovery centre](http://127.0.0.1:8787/#recovery) | Inspect failed deliveries, read the attempt history and retry a dead letter or replay a delivered event. |
| [System health](http://127.0.0.1:8787/#health) | Inspect HTTP traffic, p50/p95/p99 latency, worker heartbeats, delivery lag, alerts and route timings. Select a trace to find related events. |

**Sample.html** contains a fictional read-only preview. For real local state, open the dashboard served by FastAPI. The personal server has no authentication and is intended for one trusted user. Keep both modes on loopback.

## Run the crash demonstration

In the Paper Desk Python environment, run either command. The second also runs a small concurrency exercise.

```sh
python -B check_operations.py --requests 0
python -B check_operations.py --requests 12 --concurrency 2
```

The drill uses a private temporary SQLite file and synthetic credentials. It never opens your workspace. Two accounts propose and approve a ₹500 simulated correction. A child process exits after the audit entry commits and before delivery is acknowledged. The drill advances a test clock beyond the lease expiry, starts a new consumer and requests an additional replay. It checks that the correction appears once, both duplicate deliveries are recognized and the paper balance and reconciliations remain intact. The child exit is deliberate.

The optional workload times direct SQL-backed paper quote submissions and consumer processing. It reports throughput and observed latency on this machine. The exercise is capped at 100 requests and eight submitters. Results depend on host load and do not measure HTTP or exchange execution latency.

## How delivery works

1. The caller records an order decision, settlement entry or approval in its existing SQL transaction. A small event goes into `edge_outbox_events` on that same connection. A failed event insert rolls back the financial write. Previews and repeated commands do not enqueue duplicate events.
2. Each event has an immutable identity, an account-scoped business reference, a trace ID and a metadata fingerprint. The producer selects specific fields. It excludes command bodies, idempotency keys, statement CSVs, passwords, approval notes and adjustment reasons. A declined business decision can still be delivered successfully.
3. The worker claims a due row using a time-limited lease. PostgreSQL uses row locks and skips locked work. SQLite uses short write transactions. The worker polls locally and also wakes on relevant HTTP writes.
4. In a separate transaction the consumer writes an audit entry keyed by event ID. When the entry already exists it verifies the recorded facts and counts the duplicate. The dispatcher acknowledges only a verified projection held by its current lease. A stale worker cannot finish another worker's claim.
5. The queue supports at-least-once delivery. The audit consumer deduplicates the effect. A crash after indexing and before acknowledgement can leave a row indexed and still pending delivery. Both states are visible on the dashboard.

The indexed paper cash includes the opening balance and signed movements across available and reserved cash. A reservation by itself changes neither the total nor the settlement book. Indexed settlement cash is the net of post-trade movements, excluding opening capital. Approvals carry zero monetary effect. The two totals measure different books. Do not add them together. Check [Financial audit](http://127.0.0.1:8787/#audit) for ledger reconciliation.

The [live market stream](STREAMING.md) continues to handle quotes and paper activity independently. The financial outbox has one local audit consumer. It sends no broker order, external message, payment or market-data request. Redis outages do not erase committed SQL events.

## Failure recovery

The dispatcher uses a 30-second lease and a default budget of five attempts. Failed processing is retried with exponential backoff. Expired claims can be reclaimed after restart. Exhausted attempts move to the dead-letter queue while unrelated events continue.

| Observation | Action |
| --- | --- |
| Worker stopped | Check the local service and database, then restart the same source and workspace. An outstanding lease may have to expire. |
| Retry scheduled | Inspect the attempt history and allow automatic retries to finish. |
| Dead letter | Resolve the underlying issue, select **Retry delivery**, enter a reason and confirm once. |
| Delivered but downstream result uncertain | Inspect the event and **Replay delivery**. The audit index verifies the existing entry and records the duplicate. |
| Integrity failure | Preserve the database and compare with a trusted backup. Investigate the difference before retrying. Never edit journal rows to clear a warning. |

Neither recovery action reruns financial commands. After a connection interruption, refresh the event history before issuing a new action. The API can repeat the same request using the same idempotency key, actor, event and note. Reasons are stored in the recovery log. Keep them free of credentials and sensitive personal information.

Personal mode allows inspection and recovery. Team admins and risk managers can inspect and recover. Auditors have read-only access. Analysts and traders cannot read these operations endpoints. The server enforces access, source separation, CSRF checks and bounded request bodies. Only the current authenticated workspace can access its event history.

## Observability and APIs

The service generates a fresh trace ID for each HTTP request and returns it in `X-Trace-Id`. Events committed by the request share that ID. Follow it from the dashboard through a posting and its worker attempts. Request summaries are local to one server process and reset on restart. The SQL queue, consumer records, actor names, recovery notes and financial event trace IDs survive restarts.

HTTP duration ends when response headers are ready. The dashboard shows the last 60 seconds of requests in five-second bins, the latest 64 redacted traces, up to 4,096 latency samples overall and 256 per route. Delivery p95 uses the last 100 first acknowledgements. The health view reports dead letters, overdue work, failed or missing dispatcher heartbeats, automatic retries and HTTP pressure. With at least ten recent requests, 5% server errors or p95 of one second trigger local warnings. These are diagnostic thresholds for this project.

| Endpoint | Result |
| --- | --- |
| `GET /api/v1/ops/overview` | Account queue totals, HTTP telemetry, workers, alerts and CSRF value. Treat this response as private. |
| `GET /api/v1/ops/events` | Most recent events with optional exact `kind`, `status`, `trace_id`, exclusive `before` / `after` sequence bounds and `limit` of 1–100. Use `next_before` for older rows. |
| `GET /api/v1/ops/events/{event_id}` | Selected metadata and the history of delivery and recovery attempts. |
| `POST /api/v1/ops/events/{event_id}/retry` | Requeue a dead letter. |
| `POST /api/v1/ops/events/{event_id}/replay` | Requeue a delivered event for the audit consumer. |
| `GET /api/v1/ops/metrics` | Prometheus text format. Request counts, histograms, uptime and outbox gauges use bounded labels. |

POST requests need a JSON object containing a printable `note` of 5–200 characters, an `Idempotency-Key` and `X-Edge-CSRF`. For team sessions use the browser or follow the [access guide](ACCESS.md). The [metrics endpoint](http://127.0.0.1:8787/api/v1/ops/metrics) follows the same role checks as the dashboard. Do not put session cookies into shared monitoring configuration.

The SQL event and action journals grow with use. No automatic purge is enabled. Keep backups, monitor disk space, and run one FastAPI process per workspace. Local request correlation and metrics are available by default. Trace export and external monitoring require explicit configuration.

## Monitoring and recovery

The optional [monitoring stack](MONITORING.md) follows a request through database work and outbox delivery. The Grafana dashboard uses the existing Prometheus endpoint. Eligible Team Desk users can issue an expiring metrics-only key. The [recovery guide](RECOVERY.md) covers verified SQLite and PostgreSQL backups, multi-account storage, safe restoration and a repeatable drill. Only the operator CLI can create or restore archives.

## Load benchmarks

Use **System health → Load benchmarks** to inspect a JSON report from the [isolated API and database benchmark](PERFORMANCE.md). The report shows throughput, response percentiles, SQL calls, query plans and reconciliation checks for the measured workload. The live telemetry on this page continues to show the current server.

## Verification

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_outbox tests.python.test_operations_api tests.python.test_observability tests.python.test_check_operations
node tests/js/test_reliability.cjs
```

The integration suite checks transaction rollback, historical import, expired leases, conflicting retries, concurrent reviewers and consumers, role boundaries, sensitive-field redaction, cash invariants and request timing. The PostgreSQL job creates temporary schemas for the storage tests.
