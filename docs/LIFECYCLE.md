# Trade lifecycle and recovery

[Open the read-only example](../Sample.html#lifecycle) or run `PaperDesk.cmd` and open [Trade lifecycle](http://127.0.0.1:8787/#lifecycle). Python 3.11 or newer and the Paper Desk packages are sufficient. SQLite is the default. PostgreSQL can run locally. Docker, AWS, Redis, broker credentials and market feeds are optional for Edge-Desk and unnecessary for this exercise.

The view follows the local dashboard's simulated FIX session. It does not route a trade, change broker balances or move securities. It calculates portfolio risk directly from simulated fills and working orders. Your separate [Margin Centre](MARGIN.md) practice account keeps its own capital, collateral and liquidation settings. Changing or rebuilding the lifecycle view cannot liquidate that account. Independent TCP sessions and the separate paper OMS are outside this feed.

For transaction-level as-of queries, saved daily reports and background integrity checks, open [Financial history](http://127.0.0.1:8787/#accounting). The [late correction exercise](ACCOUNTING.md) shows how the original delivery and revised economic value coexist.

## Demonstrate a lost acknowledgement

Use a fresh paper FIX session. Open the dashboard in two tabs if you want to watch the worker update the first tab while you operate the other.

1. In [FIX gateway](http://127.0.0.1:8787/#fix), log on and send the default 100-share INFY limit buy. The order fills 40 shares at the fictional price of ₹100. The remaining 60 are working.
2. In [Clearing](http://127.0.0.1:8787/#clearing), review the batch and confirm the lock. Return to **Trade lifecycle**. Wait for **CURRENT**. Under **Overview** inspect the order and click **Trace order** to see the linked fill and batch.
3. Under **Recovery** review **Pause after commit** and confirm. Deliver 50% of the batch in Clearing. Return to Trade lifecycle. **PAUSED** means the new balances were stored and the delivery still needs acknowledgement. Applied is one ahead of Acknowledged.
4. Optionally stop and restart Paper Desk. The deliberate pause stays in effect. Choose **Resume delivery** and confirm. The worker verifies the saved event before acknowledging it. The balances must remain the same.
5. Under **Recovery** select **Simulate rejection** and confirm. Deliver 100% of the remaining amount in Clearing. The projection retries and enters **DEAD LETTER** on the third failure. Source settlement continues to be valid. Resume delivery. Only the remaining 20 shares and ₹2,000 should move in this view.
6. **Rebuild projection** replays the verified event journal. Compare the exported JSON before and after. The control history and version change. No additional trade or delivery is created.

| Stage | Effective INFY | Settled INFY | Outstanding INFY | Settled cash | Filled exposure |
|---|---:|---:|---:|---:|---:|
| Locked | 40 | 0 | 40 | ₹1,00,000 | ₹4,000 |
| Half delivered | 40 | 20 | 20 | ₹98,000 | ₹4,000 |
| Resume after pause | 40 | 20 | 20 | ₹98,000 | ₹4,000 |
| Final delivery processed | 40 | 40 | 0 | ₹96,000 | ₹4,000 |

The 60-share pending buy reserves ₹1,500 of initial margin at the default 25% rate. Cancelling it releases the reserve. The delivered quantity and 40-share position stay intact. **Bust trade** reverses a fill instead. A reversal after a batch lock creates an opposite obligation in the next open cycle. The original delivery stays in the ledger. See [clearing rules](CLEARING.md) and [portfolio margin](LIQUIDATION.md).

## Data flow

```text
Dashboard FIX session ─┬─ order status, paper marks
                       └─ execution drop copy ── clearing journal ── batches and delivery
                                     │
                      Same database transaction as the source change
                                     ↓
                   Ordered outbox per workspace, owner and session
                                     ↓
                     Apply and commit → verify and acknowledge
                                     ↓
             Positions, cash, margin, reconciliation and order history
                                     ↓
                    WebSocket revision hint → scoped FastAPI read
```

- A session epoch and logical order ID group fills and changes. Each trade ID uses the session epoch and original execution ID. Corrections and busts preserve the root. A net batch links every participating trade. Its movement is displayed once as a batch total. Filtering by order does not allocate the whole movement to that order.
- A version 1 event has a kind, data, per-session sequence and creation time. Producer transactions add events only when order facts, risk marks or the clearing journal change. Preview and duplicate requests cannot create extra deliveries. An outbox insertion failure rolls back its source transaction.
- SQLite serializes writes. PostgreSQL takes the FIX session lock before the projection row on producer and control paths. The worker locks only the projection row after checking the account recovery interlock. Each worker rechecks the cursor inside the transaction.
- A worker commits the derived state and applied cursor together. A second transaction verifies the event digest before advancing the acknowledgement. A crash between transactions leaves at most one unacknowledged application per stream. An ordinary restart resumes automatically. A drill explicitly pauses the stream until the user resumes it.
- Failed validation retries after one and two seconds. Three consecutive failures quarantine the earliest unresolved event in that session. Later events cannot overtake it. Other sessions continue. A database outage leaves the durable cursor intact. The worker polls for due work once a second. The recovery interlock suspends processing and control changes.
- The reconciliation checks compare effective executions against delivered plus outstanding legs for each symbol and INR. They compare the current broker's positions, cash, orders and marks with the complete event stream. Projection balances show only applied events. The progress counters show lag. A checkpoint discrepancy shows **DRIFT** and the verified replay. A damaged event chain or unreadable source fails closed. Rebuild cannot fix damaged source history. Restore a verified backup in that case.
- A new FIX session preserves the earlier stream. Select an archive to inspect it or finish settlement. Historical sessions that predate this feature have clearing records but may lack an order snapshot or historical marks. In that case only the original fill references and default fictional marks are available. There is no current FIX comparison for an archive.

## API and storage

Migration `0026_trade_lifecycle` creates `edge_lifecycle_events`, `edge_lifecycle_heads` and `edge_lifecycle_controls`. It seeds the event stream from verified clearing records and current FIX snapshots. Existing financial journals remain unchanged. Keep a backup before upgrading a persistent paper book. The worker runs within the Paper Desk process. Stop it by stopping Paper Desk.

| Interface | Function |
|---|---|
| `GET /api/v1/paper/lifecycle` | Current book, risk, order timeline, checks and queue progress |
| `GET /api/v1/paper/lifecycle?epoch=…` | A current or archived session owned by the caller |
| `POST /api/v1/paper/lifecycle` | Reviewed control with `action`, `epoch` and `expected` version |
| `WS /ws/v1/lifecycle` | Read-only revision hints for the authenticated owner |
| `GET /api/v1/ops/metrics` | Worker state plus apply, ack, retry, dead and storage error counters |

Controls accept `interrupt`, `reject`, `resume` or `rebuild`. Use the current version and the session's `X-Edge-CSRF` and `Idempotency-Key` headers. A repeated identical command returns the current state with a replay flag. A conflicting key or stale version returns HTTP 409. Clients cannot supply account identities, financial events or balances. Team mode limits access to the signed-in administrator or trader's own data. The dashboard export omits the CSRF token.

The digest chain detects inconsistent data. It is not a signature. This version favors transparent replay on a personal simulator. It verifies full event histories on reads and stores snapshots of changed order state. Read time and storage grow with session length. Margin and timing inputs are fictional.

## Local checks

```sh
python -B -m unittest tests.python.test_lifecycle
python -B -m unittest tests.python.test_lifecycle_api tests.python.test_lifecycle_migration
node tests/js/test_lifecycle.cjs
```

Install `requirements-test.txt` for integration checks. The API suite runs against disposable SQLite books by default. CI also exercises isolated PostgreSQL schemas. The migration test builds a disposable prior-version book with partial delivery and verifies that an upgrade leaves the original entries unchanged.
