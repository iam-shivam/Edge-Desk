# Exchange recovery

Open **PaperDesk.cmd** or **TeamDesk.cmd**, then select [Exchange recovery](http://127.0.0.1:8787/#exchange-recovery). The tab sits beside [Market depth](MARKET_DEPTH.md) and [Execution quality](EXECUTION_QUALITY.md). Everything here is for fictional liquidity and paper orders. No broker login, Redis service or Docker container is needed.

## Upgrade and run

Stop the service and back up the whole SQLite directory or the applicable PostgreSQL schemas before upgrading an existing workspace. The paper service applies the additive [0017 migration](../migrations/versions/0017_exchange_journal.py) on startup. Restore a verified backup for rollback. Existing order and ledger records stay intact. Earlier versions did not retain synthetic-only ticks, so the new history starts at the first recorded event after upgrade. Resting legacy orders keep their original priority.

From the project root with Python 3.11 or newer

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

1. Open **Market depth** and watch a symbol for a few seconds. Place a small paper order to include a customer fill. Orders affect the demo account.
2. Select **Replay & recovery**. Inspect any recorded event with the slider, event number or checkpoint buttons. Play, pause, step or change speed. Playback advances by event, independent of the original time intervals.
3. Check both sides of the reconstructed queue, resting customer orders, queue priorities and the recent trade tape. A replay holds its original end sequence until you refresh. Playback is read-only and never submits a historical ticket.
4. Choose **Verify journal & ledger** to replay from the beginning, validate the checksums and compare customer executions with the independently replayed paper account and postings.
5. Run **Isolated crash drill** to exercise recovery on a throwaway SQLite file. You can also use the command below without a running web service.

```sh
python -B -m edgedesk.diagnostics.check_exchange
```

The child process creates a new file exclusively, records a simulated tick and commits a multi-fill buy. It deliberately exits with code 73 before acknowledging the operation. The parent restores the checkpoint and tail, retries the identical intent, checks quantity and cash, compares the before and after account snapshots and reconciles the journal. It then disposes the test database. A passing drill has one paper revision and no duplicate posting. The live server is never terminated.

## What gets persisted

| Structure | Purpose |
| --- | --- |
| `edge_depth_events` | Append-only, versioned deltas per account and symbol. Maker lot changes, active customer orders when changed, simulated step, execution prints and the associated financial revision. |
| `edge_depth_snapshots` | Full projection at event 1 and every 30 events. Includes the external queue, next-priority state, working orders and the rolling tape. |
| `edge_depth_heads` | Last committed sequence and digest. Updated in the same transaction with a comparison against the previous head. |
| Existing paper records | Idempotency key, order decision, account projection, ledger postings and financial outbox. A display-only tick changes none of these. |

The [journal reducer](../edgedesk/trading/exchange_journal.py) has no wall clock or external feed. Replaying a delta reconstructs the same book without calling the matcher. Each event has a SHA-256 checksum covering the prior digest, payload, sequence and resulting projection digest. These checks detect accidental corruption. An administrator who can rewrite the entire database could also rewrite the checksums. Keep independent backups.

Matching, synthetic clock advancement and cancellations serialize through the same account lock. SQLite uses a write transaction and PostgreSQL uses a row lock. Keep the existing single-worker launcher. Publication follows the SQL commit. The in-memory projection is reused only if its sequence and digest match the durable head. WebSocket frames have a session-local sequence and a separate durable `cursor`. After a restart the browser receives a fresh snapshot.

At startup the venue checks stream counts, picks the newest usable checkpoint, verifies its fingerprint, applies the remaining events and compares working orders and the anchor with the paper account. Damaged checkpoints are skipped with a warning. Missing events, a bad tail or a disagreement with the account block matching on the affected symbol. Use the full audit to check older history before a checkpoint. Stop the service and investigate against a verified backup before resuming. No history is silently repaired. The displayed replay timer measures journal reconstruction only, excluding service startup and network latency.

Only watched symbols and symbols with resting orders advance. At one tick per second the history can grow during long sessions. The journal keeps its full history without automatic deletion. Close unused streams, monitor disk use and plan backups. Older data is paged on demand, with up to 20 frames per request. The dashboard shows the most recent ten checkpoints. Every recorded sequence can be selected directly.

## Access and API

All endpoints are local to the selected demo account. In Team Desk use the account prefix and authenticated session. Book readers may inspect and verify. Only administrators and risk managers may initiate drills. The existing POST origin, session, CSRF and rate controls apply. Bearer keys and scanner feeds cannot use these endpoints.

| Method and route | Result |
| --- | --- |
| `GET /api/v1/paper/recovery?symbol=INFY&at=1&count=10` | Historical frames, timeline, snapshot list, restart metrics and current head. Omit `at` to select the head. |
| `GET /api/v1/paper/recovery/verify?symbol=INFY` | Full journal audit, snapshot warnings, matched fill count and paper ledger verification. |
| `POST /api/v1/paper/recovery/drill` | Send an empty JSON object with the desk CSRF header. Runs a single isolated drill, with a timeout and concurrency guard. |

[Sample.html](../Sample.html#exchange-recovery) contains a read-only example. It can play recorded sample events and cannot launch a crash drill.
