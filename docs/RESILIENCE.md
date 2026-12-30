# Reliability centre

Phases 3J.5 and 3J.6 add a persistent recovery hold for paper accounts, repeatable fault scenarios and a CI release check. All three use the existing order, settlement and delivery code. The simulator has no order transport. No broker login, Docker, Redis service, PostgreSQL installation or external monitoring stack is needed for the default path.

## Try it on a disposable book

Use Python 3.11 or newer in a virtual environment at the project root.

```sh
python -m pip install -r requirements-test.txt
python -B -m edgedesk.diagnostics.resilience --output local/resilience.json
python -B -m unittest tests.python.test_resilience
```

Use a new report filename each time. The command runs in temporary directories, selects fresh SQLite files explicitly, injects failures into those instances and closes each one. The mirror test replaces the opener on a private bus. No dashboard endpoint runs faults, restores a database or shuts down a running service. No fault is injected into an existing account.

Open [Reliability centre](../Sample.html#resilience) for a fictional example. Toggle **Missing fill** and **Matching book** to compare the outcomes. Choose **Open test report** to inspect the JSON from the command. The file stays in that view. The browser checks all scenario identifiers, timings and totals. An imported report is for inspection only. It cannot authorize a recovery or make CI pass.

| Failure | Required result |
| --- | --- |
| Interruption after outbox insertion | The full transaction rolls back and one retry posts once |
| Eight concurrent orders with one key | One revision, matching acknowledgements and rejection of a changed intent |
| Expired quote | No fill or cash movement until a fresh bar arrives |
| Unavailable Redis mirror | Local updates continue and the bounded buffer reports dropped data |
| Consumer loss after indexing | Expired acknowledgement refused and redelivery counted once |
| Current snapshot | A fresh restore matches retained evidence and the original order remains idempotent |
| Stale snapshot and restart | One missing fill is detected and the restored book stays blocked |
| Posting changed during review | Final replay prevents resumption |

The interruption and lease scenarios simulate failures at transaction boundaries. The existing child-process crash tests also run in integration CI. These tests describe the tested cases only.

## Prepare for recovery

Back up the current book before upgrading. Migration `0022_recovery_control` creates an account-specific control row, a private receipt key and a decision history. Existing and new books begin open. Downgrade is blocked during a hold. Make a new verified backup **after** migration. Pre-migration backups do not have the same receipt key.

1. Start the usual Paper Desk or Team Desk. Open [Reliability centre](http://127.0.0.1:8787/#resilience) from the navigation or System health.
2. Quiesce writers, including any separate daily close process. Choose **Save recovery receipt**. Keep the newest trusted receipt separately from the database. The server checks the financial replay first. A receipt contains revision, cash in paise, settlement version, digests and an authentication tag. Protect it as financial data.
3. Make and verify a [backup](RECOVERY.md). A receipt and a backup serve different purposes. The receipt can detect a gap against a recovery point. It cannot rebuild lost orders. Retain fresh receipts as the book changes and compare with external confirmations. A receipt cannot reveal activity that occurred after it was issued.
4. Use **Place a recovery hold** only on an account you intend to pause. The form requires a receipt, an explanation and confirmation. It blocks paper decisions including new orders, simulated ticks and cancellations, settlement submissions and outbox claim, projection, acknowledgement and requeue. Read access and diagnostics continue. The hold is durable across restarts. A business halt also remains independent of recovery approval.

## Validate a restored account

Isolate the original host and stop other writers. Verify a trusted archive. Follow the [restore guide](RECOVERY.md) to prepare a separate checkout with the recovered file or a fresh PostgreSQL database. Use the correct source and workspace. On the **first launch of the restored copy**, start with the hold flag. For example, for the demo account use one of the following commands.

```sh
python -B paper_api.py --source demo --recovery-hold
python -B paper_api.py --source demo --team --workspace default --recovery-hold
```

The flag holds the selected book before its workers start and applies to team child books as they open. A regular start does not clear a hold. Do not run other instances, external dispatchers, direct SQL writers or unattended jobs against the restored database while validating. This control operates at the application level on each account. It does not lock an entire database or stop independent services. A normal restore does not start the app or choose this launch flag for you.

- **HELD** permits a comparison. Select the separately retained receipt if none is attached. The first valid receipt is pinned. Credentials and receipts from other books are rejected. Saving a new receipt is disabled while held.
- **BLOCKED** identifies discrepancies. Compare revisions, cash movement, settlement history, positions, postings, decision identities and monetary event fingerprints. A changed ledger or missing index also fails verification. Inspect the original, external records and newer backups. Restore a corrected copy in isolation and compare again. Rechecking never replaces the pinned receipt or resends a trade. There is no override for unresolved discrepancies.
- **REVIEW** requires an explicit decision. In Team Desk an admin or risk officer other than the maker must approve or return the book. Auditors can inspect status. API keys cannot change state or download receipts. In personal mode the sole operator confirms the review explicitly. This mode provides no independent second signature.
- **OPEN** resumes processing only after a second comparison inside the locked transaction. A repeated command key is idempotent. A stale version is rejected. Remove the startup flag for normal subsequent starts. Download the incident history for the most recent 30 transitions. It excludes session credentials and the receipt key. Keep sensitive details out of free-text notes.

The receipt is authenticated with a key in the database. Protect backups and application access. Someone who controls that database can replace the key or change state. Coverage includes paper and settlement history. Protect workspace configuration, bot activity and external executions separately.

## Metrics and release controls

The dashboard shows the recent 60-second fraction of responses without a 5xx status, observed P95 latency, and consumption of a 0.1% server-error budget. For example, one server error in 1,250 responses consumes 80% of that sample's budget. Failed clients and complete outages may never reach the server. Treat these numbers as short-window diagnostics. The 99.9% success, 300 ms P95 and five-minute backup age thresholds are examples. Backup age does not measure the amount of data lost. The separate Prometheus backup warning retains its 24-hour threshold. [Monitoring setup](MONITORING.md) includes a warning when `edge_recovery_hold` remains set for five minutes.

The CLI returns exit status 0 for a passing suite and 1 for a failed scenario or exceeded time budget. Invalid options and output paths return 2. For a stable test machine, `--max-seconds 60` applies a 60-second budget to the combined scenarios. The budget includes setup and cleanup. It is distinct from the recovery drill's restart time. CI checks correctness across hosts without host-specific latency limits.

The **Release quality gate** requires the full offline matrix, database integration, resilience and [release rehearsal](DEPLOYMENTS.md) jobs. The resilience job retains `paper-resilience` JSON evidence for 14 days, including a report when a scenario fails. The aggregate check fails for failed, cancelled or skipped prerequisites. CI stores the application as a workflow artifact. AWS deployment requires a separate manual workflow. GitHub branch rules must require the gate separately to prevent merges. Hosted integration CI also tests PostgreSQL, Redis and containers. Running the app or these drills locally requires none of those services.
