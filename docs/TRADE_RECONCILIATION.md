# Trade reconciliation and paper charges

Start **PaperDesk.cmd** for a personal book or **TeamDesk.cmd** for the reconciliation inbox and independent review. Open [Trades & charges](http://127.0.0.1:8787/#trades). The default is SQLite. No broker login, external feed, Redis or Docker is needed. [Sample.html](../Sample.html#trades) shows a fictional comparison offline.

Before upgrading an existing book, stop the server and back up the local database directory or the relevant PostgreSQL schemas together. The paper service applies migration [0015](../migrations/versions/0015_trade_batches.py) on startup. Rollback requires a verified backup.

## Five-minute demonstration

1. Simulate two purchases in the same symbol for equal quantities on **Paper desk**. Check that both filled. Under **Trades & charges**, load the IST trade date. Replayed fills include unsettled trades. They exclude historical experiments.
2. Expand **Brokerage & tax settings**. Review the delivery or intraday example and enter rates as percentages and the cap as rupees. Confirm the account schedule before importing. See [charge calculations](CHARGES.md) for rate sources, rounding and limits.
3. Export the paper CSV and retain an unchanged copy. In a second copy increase the first price by ₹1 and decrease the second by ₹1. Leave IDs and fees intact. This exercise changes two executions without changing gross turnover.
4. Preview the edited copy. Both prices should be flagged. Confirm the import to save the comparison. In Team Desk open the linked case, assign an investigator and write a note. A repeated import with unchanged executions and schedule should return the same batch.
5. In the case submit the original CSV as corrected evidence. Ask a separate risk manager or administrator to review. A reviewer cannot be the importer or the investigator. In personal mode the comparison is available in history without an approval workflow.
6. Check that the original paper balances and settlement events are unchanged. Download the comparison as JSON for offline investigation. Keep reports private.

A self-export tests the workflow only. For an independent check, map external data into the schema below. The service cannot infer which real broker order corresponds to a simulated order. Do not supply credentials or unrelated personal fields.

## CSV format

Use the [synthetic format example](../examples/tradebook.example.csv) or export the current paper day for the exact IDs. Use one row per execution and the following header.

```csv
trade_date,execution_id,order_id,symbol,side,qty,price_inr,charges_inr
2025-02-14,2-1,1,INFY,BUY,2,100.00,0.03
2025-02-14,3-1,1,INFY,BUY,2,102.00,0.04
```

- UTF-8, one IST date, at most 2,000 rows and 256 KiB. Prices are positive rupees, charges are nonnegative rupees and both take up to two decimal places. Quantities are positive whole shares.
- Match the execution ID to the paper fill ID. A provided but unknown execution ID is an exception. A blank ID permits matching within the order. The matcher compares each partial fill independently and flags duplicate or ambiguous evidence. It never averages prices to force a match.
- A blank final value skips fee verification on that row. Zero explicitly claims zero fees. A header-only statement reports every expected execution as missing.
- The exception count measures displayed comparison lines. An ambiguous group can have separate expected and reported lines. The inbox shows signed shares (purchases positive) and signed cash (sale proceeds positive). If reported fees are omitted, compare gross cash. Differences are reported minus expected.
- The comparison covers one product and one fee schedule across the selected day. Check date-specific rates yourself. No CSV import changes balances, positions, taxes owed or broker orders.

## API and permissions

Use the local paper session, JSON and the dashboard's CSRF header. Each POST uses an `Idempotency-Key` of 1–96 letters, digits, underscores or hyphens. Use a fresh key for a new instruction. Reuse the key after a network failure. Team API keys do not grant access. Session rate limits apply.

| Route under `/api/v1/trades` | Team access | Result |
| --- | --- | --- |
| GET with optional `?trade_date=YYYY-MM-DD` | Admin, risk, trader, auditor | Current settings, presets, expected fees, CSV template and last 50 imports |
| POST `/settings` | Admin, risk | Save a version using `settings_version`, `settings` and optional `trade_date` |
| POST `/preview` | Admin, risk, trader | Compare with draft rates without storing the comparison |
| POST `/import` | Admin, risk, trader | Commit with the saved schedule, or queue a larger comparison |
| GET `/batches/{id}` | Admin, risk, trader, auditor | Status, frozen settings and result for this account |

For preview and import send `trade_date`, `revision`, `version`, `settings_version`, `settings` from the GET result and `csv_text`. JSON amounts are integer paise. A stale revision or fee version returns HTTP 409. Refresh before retrying with a new key. Preview is read-only. A successful import stores normalized rows and findings, including execution references, without the raw CSV file.

## Recovery and review

Imports of more than 100 external rows or paper fills return HTTP 202. The local process drains the SQL queue on startup and after submission, with up to four waiting jobs per account. Keep the paper service running for that account. Reopen the batch in history to check progress. The queue checks the original operator's role and the day's executions again. If either check fails, correct the cause and submit with a new key. An interrupted transaction leaves the job queued. No separate service needs to be installed.

A normalized statement, execution snapshot, trade date and rate version identify the comparison within a book. Each conflicting team batch creates one [case](DAILY_CLOSE.md) atomically with its report and investigation receipt. Corrected evidence uses the original schedule and trade date. Where fees were supplied originally, include them on all corrected fills. A changed book revision invalidates pending review. Financial postings stay behind the existing approvals process.

If the original rates were wrong, an administrator or risk manager can save corrected settings. Import the evidence again with those rates. When the new batch matches, enter its ID with the same CSV in the original case. The server checks the book, date, higher schedule version and each comparison line. The reviewer can inspect both batches. A symbol change shows the paper instrument followed by the reported one and always receives high severity.

## Run the checks

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest tests.python.test_charges tests.python.test_trade_match tests.python.test_trade_api tests.python.test_trade_store
node tests/js/test_trades.cjs
```

The SQL tests cover concurrent duplicate uploads, rollback after case insertion, restart, role revocation, account separation and independent review. Use a disposable database for the optional PostgreSQL CI lane.
