# Paper Desk · phases 3A and 3B

**Paper only.** This account has fictional capital, long-only holdings, a separate order book and a double-entry ledger. No endpoint sends an order to a broker. The earlier **Paper trades** tab still shows the scanner's separate, rule-based forward tests.

## Financial history

[Financial history](http://127.0.0.1:8787/#accounting) compares paper FIX balances by effective date and recorded time. [Save a close and trace a correction](ACCOUNTING.md), or inspect the automatic integrity checks.

## Trade lifecycle

[Trade lifecycle](http://127.0.0.1:8787/#lifecycle) follows the dashboard FIX session automatically. See [the recovery exercise](LIFECYCLE.md) for a 40-share fill, 50% delivery and restart after a lost acknowledgement.

## Margin Centre

See [portfolio risk and paper liquidation](LIQUIDATION.md) for optional automatic reductions, synthetic scenario floors, collateral limits and historical replay. Both models can run locally with SQLite.

[Margin Centre](http://127.0.0.1:8787/#margin) provides a separate virtual margin account with simulated order holds, mark-to-market P&L, collateral, haircuts and deadline monitoring. See [the guided exercise](MARGIN.md) for the margin call and approval paths.

## FIX clearing

[Clearing & netting](http://127.0.0.1:8787/#clearing) reads simulated FIX executions automatically. Review the net obligations, lock a date and deliver a whole or partial batch. The [clearing guide](CLEARING.md) explains rounding, closures, retries and reversals. The portfolio Settlement tab is unchanged.

## FIX connectivity

Open the [FIX gateway](http://127.0.0.1:8787/#fix) in demo mode to submit fictional orders and compare the venue record with broker reports and an independent copy of each execution. Preview corrections or trade busts under **Trade lifecycle**. Expand **Exposure by symbol** to stress simulated valuations without changing execution prices. Saved sessions use the workspace database and stay separate from the main portfolio. **Simulate connection failure** runs an independent recovery test. The [gateway guide](FIX_GATEWAY.md) covers restart, replay and the optional standalone loopback server.

## Simulated exchange

[Market depth](MARKET_DEPTH.md) uses the same demo account, order IDs, risk limits and cash reservations as the original paper ticket. Select **Market depth** for price-time matching, ten displayed levels per side, partial fills and time-in-force policies. The original ticket continues to use the single-quote rules described below.

Use [Exchange recovery](EXCHANGE_RECOVERY.md) for historical queues and crash testing, and [Execution quality](EXECUTION_QUALITY.md) for a per-order cost breakdown and CSV export. Back up existing databases before the automatic migration to 0017.

## Financial event delivery

[Event monitoring and recovery](OPERATIONS.md) run in both Paper Desk and Team Desk. A local background worker indexes committed events. You can inspect pending deliveries, trace related changes, review system health and run a crash simulation in a temporary database. Back up existing books before the first startup.

## Team mode

Run **TeamDesk.cmd** for [named accounts, role checks and financial approvals](ACCESS.md). The launcher provisions a dedicated team workspace, with SQLite by default. Personal mode remains available via **PaperDesk.cmd**. The direct limit and settlement write examples in the personal guides require an approval request in team mode.

## Experiments and post-trade accounting

Launch the same service for [walk-forward research](STUDIES.md) and [settlement and reconciliation](SETTLEMENT.md). Experiment workers store their checkpoints in SQL. The separate delivery book reads paper executions and records simulated settlement batches, actions and reconciliations. It leaves the underlying trading account unchanged. New migrations apply automatically on startup. Keep a backup before upgrading.

## Historical simulation

Use [Market replay](REPLAY.md) to run a historical session with separate simulated cash, orders and fills. Replay does not modify your Paper Desk positions or ledger. Back up any existing database before the first startup, which adds the optional replay archive table.

## Portfolio reports

After a simulated fill, choose **Review holdings in Portfolio risk** to save a separate, versioned risk report. The worker processes saved snapshots without changing the ledger or placing orders. The [risk guide](RISK.md) covers the additive database migration, historical loss estimates and retry controls. Back up an existing database before upgrading.

## Start on Windows

1. Open **PaperDesk.cmd**. Python 3.11 or newer must be on PATH. The launcher uses a project-local virtual environment. A new installation needs internet access for the Python packages. It does not install Docker, PostgreSQL, a Windows service or a scheduled task.
2. Open [Paper Desk](http://127.0.0.1:8787/) after startup. It starts with ₹1,00,000 of virtual cash on a new account. The remaining dashboard tabs load alongside it. Leave the console running. Press Ctrl+C there to stop.
3. Orders and balances persist between sessions in `local/paperdesk.sqlite3` by default. Save a backup only after closing the worker. Keep the database and any sidecars private.

For an offline preview, open **Sample.html**. Saved HTML exports contain a fictional example account, even when the other panels contain public market information. They cannot submit orders. The original **Start.cmd** continues to run the earlier research service on port 8765.

## Try a three-minute demo

The [Live stream tab](STREAMING.md) shows the committed outcomes of these actions. Open it to test reconnects or compare a CSV snapshot against the same account.

- Select INFY. Place a limit buy for 3 shares at ₹1,000.50. On the default fictional feed the order rests and reserves ₹3,001.50.
- Under **Simulate a quote**, choose INFY, enter ₹1,000.19 and volume 1. One share fills. Cancel the remaining two shares to release ₹2,001.00. The price improvement releases another ₹0.31 at the time of the fill.
- Inspect **Positions** and the ledger. Select an order ID to see just its entries. Use **Reconcile account** to compare the stored projection and SQL postings with a replay of the original events.
- Use **Edit limits** to set a small daily loss threshold. Lower the INFY mark sufficiently to breach it. The simulator cancels outstanding buy commitments and blocks new buys through the end of that IST day. You can still sell available shares within the per-order cap.
- **Halt & cancel all** cancels remaining orders and blocks both buys and sells until resumed. It leaves holdings in place. Resume does not override the daily loss limit.

## What runs where

| Choice | Storage | Good for |
| --- | --- | --- |
| PaperDesk.cmd | SQLite by default | Personal demos and local development |
| FastAPI with PostgreSQL environment variables | A dedicated PostgreSQL database | Concurrent requests, constraints, row-lock tests |
| [Docker Compose](DOCKER.md) | Separate PostgreSQL 16 container and volume | Reproducing the two-service setup on another machine |

Docker is optional. All three paths use the same Python order and risk engine, endpoints and dashboard. Switching databases opens the account stored in that database. SQLite history is never automatically copied into PostgreSQL.

## Manual setup

From the Edge Desk folder, run the following in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B paper_api.py --source demo
```

To use PostgreSQL directly, provide an existing **dedicated** database and a role with table creation privileges in its schema. The service applies its Alembic migration on startup. For example, in PowerShell, after stopping the previous process, adapt these non-secret values to your database. The password prompt avoids a literal in command history.

```powershell
$env:EDGE_PG_HOST = "127.0.0.1"
$env:EDGE_PG_PORT = "5432"
$env:EDGE_PG_DATABASE = "edge_paper"
$env:EDGE_PG_USER = "edge_paper"
$env:EDGE_PG_PASSWORD = [System.Net.NetworkCredential]::new("", (Read-Host -AsSecureString "Database password")).Password
.\.venv\Scripts\python.exe -B paper_api.py --source demo
```

Use a fresh terminal without the `EDGE_PG_*` settings for SQLite. The native launcher reads environment variables. The optional Compose setup reads its own private .env file. A partial or failing PostgreSQL configuration surfaces an error. [Check the active storage](http://127.0.0.1:8787/api/v1/health) before placing simulated orders.

## Price sources

- **demo** uses deterministic fictional marks and 1,000 units of initial liquidity per symbol. Subsequent price and volume changes come from the simulation form. No network feed or trading account is required.
- **public**, **kite** and **monetry** each open a separate paper account. Start with `python paper_api.py --source public` using the virtual environment. Use the existing broker login only for sources that require it. A worker imports new completed five-minute bars from Market radar. Scanner mode disables manual prices. It can be empty outside market hours or when a vendor has delayed data.
- The importer accepts recent weekday closes from 09:20 to 15:30 IST and ignores zero-volume bars. It checks that the bar is under six minutes old and uses at most one million shares of displayed bar volume per mark. The same symbol and timestamp cannot create a second liquidity pool. No exchange holiday calendar is applied. Stale marks stay visible for valuation. Stale symbols cannot receive new orders.
- The launcher has no notification, order-routing or automatic strategy submission flags. Quant lab and trading signals remain independent. Never interpret a simulated fill as a broker confirmation.

## Execution rules and accounting

| Default | Value |
| --- | --- |
| Initial capital | ₹1,00,000 |
| Order value | ₹25,000 maximum |
| Single stock | ₹50,000 maximum |
| Total gross exposure | ₹1,00,000 maximum |
| Daily loss | ₹3,000 |
| Brokerage, taxes, interest and slippage | Omitted |

The UI accepts rupees. API money fields and ledger balances are integer paise. Orders use positive whole-share quantities. There is no leverage, short selling or margin. The daily baseline uses previous marks at the first command of each IST day. View-only reads show the equivalent rollover. Price changes can move an existing holding beyond its limit. There is no forced liquidation.

Eligible orders compete for the same simulated volume in submission order. A market order uses the current mark, a limit order fills at its limit or better, and a stop becomes a market order once triggered. An unfilled remainder waits for new volume and can survive a restart or session boundary. Buy orders reserve cash. Sells lock existing units. Checks repeat when prices gap. A gap that violates a cash or risk constraint can cancel an order. Partial exits use proportional cost rounded to paise. The final sale consumes the residual cost.

This simplified simulator omits exchange queue position, order-book depth and broker rules. A bar close and its volume cannot establish whether an actual fill was possible. Its results do not demonstrate expected returns.

## API and persistence

Open the [OpenAPI schema](http://127.0.0.1:8787/openapi.json) or [health endpoint](http://127.0.0.1:8787/api/v1/health). All paper account routes use the prefix `/api/v1/paper`.

| Method and suffix | Behaviour |
| --- | --- |
| GET at prefix | Account, quotes, positions, risk state, orders, postings, revision and CSRF token |
| POST /order | symbol, side BUY or SELL, kind MARKET, LIMIT or STOP, qty and optional integer price |
| POST /cancel | order_id |
| POST /tick | symbol, price and volume in demo mode |
| POST /halt | enabled boolean |
| POST /limits | max_order, max_symbol, max_gross and daily_loss |
| GET /reconcile | Compare replayed decisions, account snapshot and SQL postings |
| POST /statement | Compare a local CSV with the paper account. Supply csv_text and the CSRF header. This read-only operation needs no idempotency key. |

Send JSON with the current `X-Edge-CSRF` token and a unique `Idempotency-Key` on every paper POST. Reuse the exact key and payload on retry. The original receipt is returned alongside the current account. Reusing a key for different instructions returns HTTP 409. Business declines also return 409 and are recorded. Invalid payloads return 422. The service trusts a single local user. The token and origin checks guard browser requests but provide no user authentication. Other local processes can access this service. Keep it on loopback and never publish its port to the internet.

Each decision runs in one transaction. PostgreSQL takes a row lock on the account. SQLite acquires the write lock before reading balances. A unique account and intent constraint prevents a retry from creating another fill. One database transaction stores the new projection, the event and any postings. The application appends events and postings without updating prior entries. Database administrators retain write privileges. [PostgreSQL locking](https://www.postgresql.org/docs/16/explicit-locking.html) · [SQLAlchemy SQLite transactions](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html)

The internal replay checks stored instructions and the normalized journal. A separate statement check accepts normalized CSV data. Neither comparison changes the ledger. The single-process design keeps a full JSON account projection and replays history periodically and on demand. It is intended for modest personal workloads. Retain a backup before changing the execution model or migrating the schema.

## Tests

Install `requirements-test.txt` in a development environment. From the repository root, run `python -B -m unittest discover -s tests/python -t . -v` and `node --check frontend/js/trading.js`. For PostgreSQL, explicitly select a disposable test database with the settings above and set `EDGE_TEST_PG=1` for `python -B -m unittest -v tests.python.test_paper_api`. Each test creates and removes only its own randomly named schema, so the test role needs schema creation permission. Do not use a production database. Without the optional backend dependencies the original standard library dashboard and core tests still run.

The concurrency test submits two ₹10,000 reservations against ₹15,000, retries the winner 100 times and reopens storage. Other tests inject a failure before commit, tamper with a test posting by ₹1, exercise the halt switch and verify scanner isolation.
