# Financial history and integrity

Run `PaperDesk.cmd` and open [Financial history](http://127.0.0.1:8787/#accounting) or [the recorded example](../Sample.html#accounting). Python 3.11+ and the normal Paper Desk requirements are sufficient. SQLite is the default. PostgreSQL is supported. The feature needs no Docker, AWS, Redis, broker credentials or market feed.

This is an educational paper simulator with fictional balances and prices. Each workspace, signed-in trader and FIX session has its own reports. The source is the [dashboard FIX lifecycle](LIFECYCLE.md). The separate Paper Desk OMS, editable Margin Centre practice account and independent TCP sessions keep their own books. Nothing here routes orders, changes cash or repairs source entries.

## Reproduce a late correction

1. In a fresh [FIX gateway](http://127.0.0.1:8787/#fix) session, log on. Set the INFY limit buy to **40 shares** at ₹100. Send it and check that all 40 fill.
2. In [Clearing](http://127.0.0.1:8787/#clearing), lock the earliest batch. Deliver **100%** on its simulated due date. This date can be later than the computer's date.
3. Open **Trade lifecycle → Financial history** and wait for **Verified**. Keep the delivery date selected. Choose **Save close** and **Confirm close**. This preserves the latest verified column for that date, including its event number. One immutable report is allowed per session and day.
4. In a second tab open the same FIX session. Under the active execution select **Correct**. Enter ₹99.95, keep 40 shares, choose **Price error**, preview and confirm. Keep the original batch intact.
5. Return to Financial history. Select **Use saved close** if you previously selected another transaction. Inspect the original trade ID and the correction in **Later information**. Choose **Integrity checks** to review the journal and cash controls. **Export JSON** saves the comparison, recorded events, controls and report references without the CSRF token.
6. Choose an earlier recorded time to inspect balances before delivery. Changing the effective day resets the recorded-time selection. Click **Compare** to apply the new selection. The saved report stays unchanged.

| Measure | Saved close | Restated | Change |
|---|---:|---:|---:|
| INFY shares | 40 | 40 | 0 |
| Position cost | ₹4,000 | ₹3,998 | −₹2 |
| Trade cash | ₹96,000 | ₹96,002 | +₹2 |
| Settled cash | ₹96,000 | ₹96,000 | ₹0 |
| Outstanding cash | ₹0 | ₹2 | +₹2 |

The original delivery still accounts for ₹4,000. The simulator carries the ₹2 difference into a later clearing cycle. The ₹100 fictional mark leaves market value unchanged.

## Two time dimensions

- **Effective day** is the IST business date being valued. Fills use their trade day. Corrections and busts follow the original execution through the chain. Settlements stay on their actual simulated delivery day. Mark and working-order snapshots use their own recorded event day. A correction can change realized profit on an intervening sale.
- **Recorded time** is the UTC timestamp assigned inside the producer transaction after publishing its final event. All facts written together share a boundary. A monotone timestamp and the last event sequence break ties within a session. A transaction containing an order and its fill cannot be split by a query.
- **Known** uses only complete transactions through the selected cutoff. **Restated** applies everything currently recorded for the same effective day. The comparison includes paise, whole shares, simulated margin and exposure. The original column defaults to a saved close if available, otherwise to the last boundary by the end of that day in IST.
- Books upgraded from earlier versions receive one labelled baseline per nonempty session. Earlier event dates remain available for economic calculations. Precise pre-upgrade knowledge times are unavailable. Explicit requests before that baseline return a conflict. Older broker marks or order detail can be absent.
- A reviewed manual close is a snapshot at the current boundary, including on simulated future delivery dates. The worker also seals completed IST days with financial or recorded activity. It uses only boundaries known by 23:59:59.999999 IST for that day. It catches up after restart and leaves existing closes untouched. A day without any eligible recorded boundary is skipped.

## Controls and recovery

The lifecycle worker scans up to eight changed or due sessions per pass and rechecks quiet sessions roughly once a minute. Each API read also verifies the book. The dashboard listens for revision hints over the authenticated lifecycle WebSocket and falls back to polling. The monitor persists its most recent check and state transitions. The dashboard lists the latest 20 transitions.

| Check | What it validates |
|---|---|
| Event sequence and checkpoint | Versioned envelope replay, sequence, digest chain and applied checkpoint |
| Transaction times | Strictly ordered, complete boundaries bound to event digests |
| Double-entry ledger | Opening capital, valid paired postings, order reservations and financial totals |
| Delivery receipts | Independent clearing replay, unique revisions, batch membership and opposing cash and share legs |
| Clearing and FIX | Trade references, order snapshots, positions and cash agree with the source |
| Cash and inventory | Independently recomputed positions, obligations and margin agree with the complete lifecycle |
| Saved closes | Replay at the original boundary, report proof and a separate inventory of saved dates and proofs |

**Catching up** means the journal is ahead of acknowledgement. New closes wait. **Blocked** suppresses totals and additional closes. An archived book has no active broker ledger to verify. Those checks are explicitly marked archived. Review the finding before acting. A damaged derived checkpoint can be rebuilt in [Trade lifecycle](LIFECYCLE.md) when the source verifies. For corrupt journals or missing reports preserve the affected book for inspection and recover from a verified [backup](RECOVERY.md). No automatic financial correction is posted.

The digests detect inconsistency and accidental changes. A database administrator can alter the data and its proofs. These controls provide no external attestation. Each read replays the journal and verifies saved reports against the current implementation of the paper rules. Cost grows with session length and number of saved closes. Retain the original software revision with backups for reproducible results.

## API and verification

| Interface | Behavior |
|---|---|
| `GET /api/v1/paper/accounting` | Latest session, integrity result, available boundaries, changes and saved dates |
| `GET /api/v1/paper/accounting?day=2026-12-21&through=4` | IST date and inclusive final event number of a transaction in this book |
| `GET /api/v1/paper/accounting?day=2026-12-21&known_at=2026-12-21T18:29:59Z` | Latest transaction by an offset-aware timestamp. Choose one cutoff parameter |
| `POST /api/v1/paper/accounting` | Save a reviewed close with `epoch`, `day` and `expected` equal to the current tail |
| `GET /api/v1/ops/metrics` | Process counters under `edge_finance_` for scans, blocked checks, automatic closes and errors |

Use the optional `epoch` query parameter for a previous session owned by the caller. In team mode the admin and trader roles can access only their own simulation. POST needs the normal `X-Edge-CSRF` and `Idempotency-Key` headers. Identical retries return the existing result. Stale expectations, conflicts and incomplete transaction boundaries return HTTP 409. The recovery hold suspends close writes and background checks. The migration is `0027_financial_integrity`. Back up persistent paper books before upgrading.

Run tests locally with the optional `requirements-test.txt` dependencies. Hypothesis generates 100 deterministic cases for partial delivery, realized profit and late repricing.

```sh
python -B -m unittest tests.python.test_accounting tests.python.test_accounting_properties
python -B -m unittest tests.python.test_accounting_api tests.python.test_lifecycle_migration
node tests/js/test_accounting.cjs
```
