# Phase 3G · Daily close and reconciliation cases

The same inbox also accepts [trade-level exceptions](TRADE_RECONCILIATION.md). For those cases submit a corrected tradebook for the original trade date. Balance statements apply only to settled-book cases.

For [corporate action discrepancies](ASSET_SERVICING.md), record the corrected credit in Corporate actions and confirm its reference in the inbox. The audit worker remains read-only for benefits by default. The separate payment sweep runs in the paper dashboard or when the headless command includes `--include-entitlements`. Only an explicitly approved paper benefit can be posted.

Edge Desk can check the settled paper book after the trading day and keep a record of discrepancies until a second person reviews the evidence. These are paper workflows. Scheduled work cannot trade, deliver securities, change cash balances, approve corrections or resolve cases.

## Start locally

Back up the data first. Stop the existing server and copy the whole SQLite data directory, including the account files. For PostgreSQL keep the directory and book schemas in one consistent backup. Migrations **0013** and **0014** add scheduling, decision history, cases and command receipts. They run on opening or scanning each book. Rollback requires a verified backup.

On Windows launch **TeamDesk.cmd**. Alternatively, in a Python 3.11+ virtual environment run

```sh
python -m pip install -r requirements.txt
python paper_api.py --team --source demo --setup
```

Open [Daily close](http://127.0.0.1:8787/#daily-close) or [Reconciliation inbox](http://127.0.0.1:8787/#cases). Use the same tabs inside additional accounts. **PaperDesk.cmd** supports personal audit scheduling. Case management requires named team members. The sample and research dashboard show fictional previews. Everything here works with SQLite and no broker login, Redis or Docker.

## Run the daily audit

1. Choose the paper account in **Workspaces**. Under **Daily close**, enter a reason and confirm the change. Repeat for each account you want to include. Team administrators and risk managers have this permission. The default is off. The optional process setting `EDGE_EOD_AUDIT=1` applies to books without a saved override.
2. Leave the single Edge Desk server running. A browser can be closed. On startup and at approximately one-minute intervals the supervisor reads the account directory and checks active books. It rotates between organizations, with at most two organizations in flight and one audit per organization at a time. A suspended account is excluded. Suspension waits for an already admitted check to finish.
3. At or after 16:00 IST the scheduler uses the book's configured working calendar. A same-day fill or due obligation makes a book eligible. Inactive days, weekends, configured holidays and books projected into the future do not receive a scheduled snapshot. An inactive book can qualify later on the same date.
4. Review results in **Daily close** and the posting in **Financial audit**. A home administrator can see processing status across accounts. Balances, notes and case details stay in the individual book. View the local worker's last scan and refresh after a policy change.

| Status | Meaning and action |
| --- | --- |
| Pending / running | The cutoff is pending or a worker has claimed the job. |
| Completed | A scheduled receipt exists. Review any audit differences in Financial audit. |
| Skipped | Check eligibility, holiday settings or policy. |
| Retry scheduled | The next eligible sweep can retry after the delay or lease expiry. |
| Failed | Check the book and storage. Admin or risk can request a reasoned retry for today's failed job. |
| Missed | The date passed without an observed close. Investigate manually. No historical balance was invented. |
| Unavailable | The supervisor could not inspect that book. Check storage and permissions. Other books continue. |

The policy and job tables use the book's own database or schema. Claims use a token, version and expiry. The existing settlement transaction inserts the audit and its outbox event together. If a worker exits before acknowledging that transaction, the next eligible worker reconciles the durable receipt using the business date. The UI shows the latest 90 jobs and 50 policy or retry decisions. Previously unobserved business days after opt-in can be flagged even when historical eligibility is uncertain.

### One pass with the server stopped

Run the following from the project directory against an already initialized team workspace. Use the same database settings as the dashboard.

```sh
python daily_worker.py --team --workspace default --source demo
```

For a personal book omit `--team --workspace default`. The command prints status counts without balances, starts no broker or HTTP connections and exits after one sweep. It respects the account's saved policy, calendar and cutoff. Use it with the dashboard stopped, for example from a local task scheduler. A single pass does not keep a worker alive. Running a single pass after a failure may require another invocation after the retry delay. It will not automatically settle a due trade.

A scan can open storage for a dormant account without launching that account's interactive app. Other work such as indexing outbox events, risk jobs and experiment runs resumes when the account is opened. The server or a scheduled command needs to be running to perform an audit. If both were offline, a later start records missed dates and can finish the current date.

## Demonstrate a case with two people

Use synthetic data and separate browser profiles. In one account, sign in as an administrator and add a second person with the risk role under **Account & access**.

1. Download the current settled book CSV from **Financial audit**. Keep one untouched copy. In a second copy reduce the CASH amount by ₹500. In a fresh ₹100,000 book without holdings this would be

   ```csv
   symbol,qty,amount_inr
   CASH,0,99500.00
   ```

2. In **Reconciliation inbox**, import the modified file and confirm. The sign is statement minus settled book. An absolute amount discrepancy of ₹500 or more, or a quantity mismatch, is high severity. An identical normalized statement for the same account and date returns the existing case. A matching statement opens no case. Uploading to **Financial audit** by itself still performs only a transient comparison.
3. Assign the case and add an investigation note. Unresolved cases are flagged after 24 hours. If an actual paper correction is needed, follow [Approvals](ACCESS.md). Opening or closing a case never modifies balances.
4. As investigator, import corrected evidence and submit for review. For this synthetic exercise use the untouched matching copy while the book is unchanged. Optionally link the ID of an approved, posted adjustment, settlement or corporate action applied after the case opened. The system checks the posting against this book.
5. A second administrator or risk manager reviews the evidence. The importer and assigned investigator cannot approve it. A changed book revision, settlement version, valuation date or inactive investigator invalidates evidence. Return stale cases for a fresh comparison. Record a note to resolve or return. A resolved case can be reopened by an authorized reviewer.

In real investigations use an independently sourced statement. A copy of the internal book tests the workflow only. The app checks consistency and permissions and cannot authenticate a statement's external origin.

| Team role | Daily close | Reconciliation inbox |
| --- | --- | --- |
| Admin, risk | Inspect, configure, retry | Import, assign, investigate, independent review, reopen |
| Trader | Inspect | Import, claim an unassigned case, note, submit owned case |
| Auditor | Inspect | Read cases and history |
| Analyst | Hidden | Hidden |

Raw statement CSVs are processed transiently. The case stores the normalized differences in shares and paise, the statement fingerprint, revisions, actor names, notes, timestamps and decision history. Keep private identifiers and CSV contents out of free-text notes. The board includes open work and recent resolved cases. The 24-hour flag is a dashboard indicator and sends no external message.

## API and verification

Use the account's URL prefix for every request. Browser writes require the current anti-forgery token and an `Idempotency-Key`. The dashboard supplies these headers. Read-only API keys have no access to these routes.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/daily-close` | Policy, schedule, worker state and recent decisions |
| `POST /api/v1/daily-close/policy`, `/retry` | Change the versioned policy or retry a dated job with a reason |
| `GET /api/v1/cases` | Current statement template, members, case history and permitted actions |
| `POST /api/v1/cases/import` | Compare current balances and group differences by statement |
| `POST /api/v1/cases/{id}/{action}` | Assign, note, submit, review or reopen using the displayed case version |

A conflict (409) means to refresh and review the current state. Retrying the same request after a lost response requires its original key and unchanged inputs. The supervisor has its own bounded worker pool. Audits do not consume the research submission quota.

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_daily_close tests.python.test_cases tests.python.test_close_integration
node tests/js/test_close.cjs
```

Tests use disposable books, deterministic clocks and synthetic statements. They exercise recovery after audit commit, duplicate detection, interrupted leases, suspension, cross-account isolation, stale evidence, simultaneous reviews and transaction rollback. PostgreSQL tests use disposable schemas in the integration workflow.
