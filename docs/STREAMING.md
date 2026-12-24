# Live stream · Phase 3C

## Try the dashboard

1. Open **PaperDesk.cmd** and visit [Live stream](http://127.0.0.1:8787/#stream). It also appears as tab 16. Leave the console open. A fresh installation or dependency update needs internet access. Use Python 3.11 or newer.
2. The default simulation refreshes six fictional prices once a second. Select a stock to filter the event table. Watch its last 40 prices and the event sequence number.
3. Switch to **Paper desk**, place a simulated order, then return to **Live stream** and select **Paper**. The event records the decision. The ledger replay updates independently. The simulated tape cannot fill an order. Only the separate Paper Desk quote form supplies execution prices in demo mode.
4. Compare a local CSV statement at the bottom of the tab. The result identifies the account revision checked and shows cash, quantity or total-cost differences. For a new untouched account use the two-line file below.
5. Stop the server with Ctrl+C. Reopen the launcher to resume the account. The dashboard detects a changed stream session and restarts its charts.

```csv
symbol,qty,amount_inr
CASH,0,100000.00
```

**Sample.html** and **Snapshot.html** show a frozen, fictional stream. Neither opens a socket or contacts Redis. The original **Start.cmd** serves research on a separate port and links to the FastAPI application for streaming.

## Price feeds

Use one source per process. In a PowerShell terminal in the project folder, after the first launch, run one of the commands below. Stop any previous instance on port 8787 first.

| Source | Windows command | What appears |
| --- | --- | --- |
| Offline simulation | `.\.venv\Scripts\python.exe -B paper_api.py --source demo` | Synthetic marks independent of order fills |
| NSE public | `.\.venv\Scripts\python.exe -B paper_api.py --source public` | Delayed cash snapshots from the existing public board, normally polled every five minutes in regular hours |
| Monetry / Angel One | `.\.venv\Scripts\python.exe -B paper_api.py --source monetry` | The existing local Monetry SSE bridge on port 8810 with an authorized, active Angel One session |
| Kite | `.\.venv\Scripts\python.exe -B paper_api.py --source kite` | Direct Kite Connect WebSocket when both credentials below are present. Otherwise the existing Kite CLI quote snapshots, clearly marked delayed |

For direct Kite Connect streaming, set `EDGE_KITE_API_KEY` and `EDGE_KITE_ACCESS_TOKEN` in the server process environment using your private credentials. A valid session and market data entitlement are required. Keep credentials out of the browser, repository, screenshots and chat. An expired session requires local renewal. The Kite CLI used by the research scanner has its own login. The stream subscribes only to the six NSE cash instrument tokens and decodes full equity quote packets. It ignores broker order messages. [Kite Connect WebSocket protocol](https://kite.trade/docs/connect/v3/websocket/)

A WebSocket connection to the local dashboard says nothing about exchange freshness. Check the feed label, time and stale status. Quotes carry integer paise and, when provided, last traded quantity. Source timestamps are converted to IST. Older updates for the same symbol, duplicate events within the retained window and bad prices are discarded. A quote is marked stale after 6 seconds for demo, 15 seconds for broker streams, 90 seconds for CLI snapshots or 360 seconds for the public board. Lag compares provider time with local receipt. The simulator has no exchange lag. Broker and public prices may be unavailable outside trading hours.

Market ticks are for monitoring only. The scanner's independent completed-bar freshness rules continue to govern non-demo paper execution. No order or trading instruction is sent over a WebSocket.

## Event flow

- **Local first.** A bounded in-process buffer keeps 512 events. HTTP `GET /api/v1/stream` returns the latest state, session, cursor, quotes, event history and health counters. The same-origin read-only WebSocket at `/ws/v1/stream?session=...&cursor=...` sends updates in batches and idle heartbeats every four seconds. On disconnection the browser retries with backoff. The cursor supports replay within the current session. When history expires or the worker restarts, the server signals a gap and the browser resets its charts. No missing ticks are invented. [FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/)
- **Paper decisions.** The service reads committed events from SQL every half second and forwards only revision, time, action, acceptance and message. Startup seeds up to 128 recent decisions. A transaction that rolls back cannot appear on this channel. Market quotes and paper decisions share a local sequence. SQL remains the durable source for the complete ledger.
- **Reconciliation.** The worker compares the reconstructed account with SQL postings on startup, after activity and about once per minute while idle. The revision and timestamp matter. A short delay after placing an order is expected. Manual replay remains available in Paper Desk.
- **Scope.** One local FastAPI worker per account and Redis namespace. Keep all ports local. This is a personal research tool without multi-user isolation. The four-second research dashboard refresh remains independent of the WebSocket.

## Optional Redis without Docker

Redis is optional. With no `EDGE_REDIS_URL` the same screen and local stream operate in memory. To use an existing private Redis server, set the variable before launching the app. Use a dedicated instance or database where possible. The Python Redis client is included with the paper dependencies. The server is separate.

```powershell
$env:EDGE_REDIS_URL = 'redis://127.0.0.1:6379/0'
.\PaperDesk.cmd
```

For a password-protected service use your secret manager to supply an authenticated URL. Keep it private. Clear the environment variable in a new terminal for memory mode. Do not expose Redis on a public interface. If using Ubuntu through WSL, start your trusted Redis instance on loopback and verify Windows can reach it. No Docker Desktop installation is needed.

The background worker publishes to `edgedesk:<source>:events` via Redis Streams, processes pending messages before new ones and maintains the latest per-symbol and account event in a hash. Consumer group `projection` acknowledges after the projection is written. Processing is at least once. Duplicate event keys are suppressed within the retained window and rewriting the latest value is idempotent. Redis can contain private paper information and quotes. Use only storage authorized for your data. [Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/)

The Redis mirror has bounded retention and a bounded retry queue. A network outage does not block paper decisions or local display. The dashboard shows queue depth, drops, errors and reconnection. A long outage or restart can lose unmirrored ticks. The Redis copy is not a permanent tick archive.

## Optional Compose overlay

The [standard Compose setup](DOCKER.md) remains usable without Redis. To add Redis to that setup, use a random hex password in the same terminal, for example in PowerShell.

```powershell
$env:EDGE_REDIS_PASSWORD = python -c "import secrets; print(secrets.token_hex(32))"
docker compose -f compose.yaml -f compose.redis.yaml config --quiet
docker compose -f compose.yaml -f compose.redis.yaml up --build --wait
```

Check **Live stream → Event processing** for Redis connectivity and processed counts. The overlay publishes no Redis port. Redis data is ephemeral. The PostgreSQL volume persists. Use `docker compose -f compose.yaml -f compose.redis.yaml down` in the same terminal to stop.

## Statement reconciliation

Export or normalize your own snapshot to UTF-8 CSV with the exact header shown above. Use a single CASH row for total cash including cash reserved for orders. Add one row per open stock with the whole share count including reserved shares and the **aggregate acquisition cost in rupees**, with at most two decimal places. Omit zero holdings. The [fictional example](../examples/statement.example.csv) matches the static Paper Desk preview. It is intentionally different from a fresh account.

The comparison accepts up to 100 rows and 16 KiB of CSV. No raw broker-specific import is assumed. The browser submits only the text to the local FastAPI service, using the paper CSRF token. The comparison neither persists the statement nor changes positions or cash. All deltas are statement minus account in integer paise and whole shares. Missing and unexpected positions are reported separately. Compare figures for the same date and account before investigating a discrepancy.

## Verification

Install `requirements-test.txt` in an isolated development environment. Run `python -B -m unittest -v tests.python.test_live_stream tests.python.test_stream_bus tests.python.test_statement_check` and `node --check frontend/js/streaming.js`. For real Redis tests, set `EDGE_TEST_REDIS_URL` to a disposable local Redis database. The tests use random key prefixes and remove only those keys. Without it, two network tests are skipped and the offline contracts still run.
