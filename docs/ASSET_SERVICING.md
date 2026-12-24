# Paper asset servicing walkthrough

Use [Corporate actions](http://127.0.0.1:8787/#corporate-actions), [Portfolio NAV](http://127.0.0.1:8787/#nav) and [Reconciliation inbox](http://127.0.0.1:8787/#cases) in the same paper account. The workflow requires no brokerage connection, Docker container or Redis service.

### Start locally

Stop the paper server and back up the whole SQLite directory or the applicable PostgreSQL schemas before upgrading. The paper service applies [migration 0016](../migrations/versions/0016_asset_servicing.py) on startup. Restore from a verified backup to roll back. Use **PaperDesk.cmd** or **TeamDesk.cmd** on Windows. To launch the personal demo from a Python environment, run these commands at the project root.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

Open the address above after startup. For the independent approval flow, run `python -B paper_api.py --source demo --team --setup` instead. Enroll a second risk manager or administrator through **Account & access**. Use separate authenticated sessions for the operator and reviewer. Personal mode lets a single user explicitly confirm their own paper action.

### Reproduce a discrepancy without waiting several days

The deterministic SQL integration exercise uses a disposable book and a controlled clock. Run from the repository root with Python 3.11 or later.

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_servicing_store.ServicingStoreTests.test_record_date_survives_sale_concurrent_payment_and_credit_case
```

1. The book buys 100 shares at ₹100 and records delivery. A simulated announcement promises ₹5 per eligible share. At the record-date cutoff the engine freezes 100 shares and a ₹500 receivable.
2. A second operator approves the terms. A sale of 40 shares after the record date changes the current position to 60. The original eligibility stays at 100.
3. On the payment date two workers race. One posts a ₹500 paper dividend and one sees the completed event. A shift from receivable to cash leaves NAV unchanged at the same mark.
4. Two reports of ₹450 create a single discrepancy case for −₹50. The investigator records the corrected amount under **Corporate actions**, then confirms the action reference in the inbox. Independent review closes the case.
5. The test verifies the trade journal did not change. The paper benefit is in the separate settlement ledger. A simulated crash between recording a payment and recording the decision rolls the entire operation back in the companion recovery test.

### Operate the dashboard

- Use the [CSV example](../examples/actions.example.csv) to see the format. The dates are fictional. An account with no delivered shares on those dates will be ineligible. Start with dates covered by the actual paper book for a payable example. NSE research notices can supply a starting point. Verify the reference, symbol, payment and eligibility dates, amount or ratio before registering anything.
- The [eligibility rules](ENTITLEMENTS.md) use settled holdings through the record date. The server checks dates approximately once a minute while running. A frozen event awaits confirmation. Team approval requires an active administrator or risk manager other than the submitting operator. Approval authorizes a future simulated payment. The worker checks authorization again at payment.
- Return an approved event before changing or cancelling it. Amendments retain the reference and require a fresh decision. Previously paid terms are immutable. The direct settlement screen is for separate manual examples. Avoid recording the same benefit twice.
- For a discrepancy enter the actual credited cash and additional shares. Enter zero for the unused side. In Team Desk assign the case, correct the reported values in **Corporate actions**, and submit the reference for independent review. A pending or resolved case locks the credit inputs until returned or reopened. Personal mode records the difference without a shared inbox.
- Under **Portfolio NAV** preview valuation marks and inspect warnings. A split or bonus requires an adjusted price. Save a complete snapshot to add the current date to the chart. Prior versions remain available by ID. A different IST date, holding, action decision or saved snapshot requires a fresh preview. [The accounting guide](PORTFOLIO_NAV.md) details cash flows, gross returns and contribution calculations.

### Scheduled processing and recovery

The dashboard supervisor checks active books including sleeping team accounts. Suspending a book excludes it from scheduled processing. The daily audit setting is independent of approved benefit payments. With the server stopped, use one of these commands for one explicit sweep, or run it from a local scheduler.

```sh
python -B daily_worker.py --source demo --include-entitlements
python -B daily_worker.py --source demo --team --workspace default --include-entitlements
```

Omit the flag for the original audit-only command. Stopping the process pauses processing. Starting it again checks due approvals on the next working day. A delayed payment uses the actual processing date and keeps the original terms. Check **Corporate actions** for review flags. Fractional shares, uncertain delivery histories and failed evidence checks require investigation. No automated process resolves a case, changes a trading limit or places a broker order.

### API and data boundaries

Use the local paper session. Supply JSON, the current CSRF header and an `Idempotency-Key` on POST. Use a new key for a new instruction. Retrying the same command with the same key cannot post twice. Team API keys have no permission for these pages. In this table a book reader is an administrator, risk manager, trader or auditor. Money in JSON is integer paise.

| Route under `/api/v1` | Team access | Purpose |
| --- | --- | --- |
| GET `/corporate-actions` | Book reader | Terms, progress, decisions and allowed commands |
| POST `/corporate-actions/import` | Admin, risk, trader | Register validated `csv_text` atomically |
| POST `/corporate-actions/{id}/amend` | Submitter or admin/risk | Replace unposted terms with one CSV row |
| POST `/corporate-actions/{id}/freeze` | Admin, risk, trader | Recalculate after cutoff |
| POST `/corporate-actions/{id}/approve`, `/return`, `/cancel`, `/process` | Admin, risk | Review or process a due instruction |
| POST `/corporate-actions/{id}/reconcile` | Admin, risk, trader | Record `reported_cash` and `reported_shares` |
| GET `/nav`, GET `/nav/snapshots/{id}` | Book reader | Current preview, history or an immutable valuation |
| POST `/nav/preview` | Book reader | Value manual marks without changing the book |
| POST `/nav/snapshot` | Admin, risk | Save a verified valuation |

For an action command include its current `version` and a printable `note` of 5–200 characters. For NAV send `today`, `revision`, `version`, `action_version`, `snapshot_version` from the current response plus `marks`, a symbol-to-paise map. An empty map requests available quotes. Use HTTP 409 as a signal to refresh and review.

SQL transactions serialize on the account row. In team mode the role change lock precedes the account lock. The settlement entry, outbox notification and action history commit together. A unique reference, separate record-date uniqueness check and stable settlement request key protect against retries. The NAV store keeps immutable snapshots and selects the newest saved version for each date when linking returns.
