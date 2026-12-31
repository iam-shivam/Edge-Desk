# Settlement and financial audit

Start **PaperDesk.cmd** and open [Settlement](http://127.0.0.1:8787/#settlement). A new account initially has no obligations. To try the flow without a broker, use a simulated market buy on **Paper desk** and check that a fill occurs. The delivery book follows the selected paper account. Replays and experiment executions remain separate. **Sample.html** includes an independent fictional delivery example.

The [FIX clearing simulator](CLEARING.md) is separate. Use it for netting, partial delivery and failure drills on simulated FIX executions.

## Try a daily close

1. Inspect the trade date, pending amounts and due date. To model a bank or exchange closure, enter its date in **Settlement calendar** and review the proposed list before saving. This replaces the entire custom calendar and recalculates unsettled dates. Recorded deliveries retain their original dates.
2. Choose **Preview** for a future working date, or use the next due date shortcut. Previewing does not save a change. A confirmed entry on a future date advances the minimum book date. Use the demo account for time travel. Later paper fills still require an explicit settlement, even when the simulated book date is already past their due date.
3. **Settle due fills** stages a single batch of all eligible fills. Review and confirm to append the batch. This affects only the settlement book. A stale account revision or book version requires a refresh.
4. On [Financial audit](http://127.0.0.1:8787/#audit), compare paper cash and settled balances. Inspect the journal check. Record a snapshot or export history as JSON. The export can include private reasons for corrections and must be kept local.
5. Export the settled book CSV. Compare a separate statement in the same format, or edit one value in a copy of the export to test discrepancy detection. Comparing the book with its own export is only a format check.
6. A signed adjustment is an explicit simulated cash entry with a reason. Correct a mistake with an opposite entry and a new reason. Recheck the statement after any balance change. No comparison automatically posts corrections.

## Model and boundaries

The model uses a simplified T+1 working-day convention inspired by the [NSE Clearing settlement cycle](https://www.nseclearing.in/clearing-settlement/capital-market/settlement-cycle). Saturdays, Sundays and manually listed non-settlement dates are skipped. There is no automatic holiday feed, actual broker settlement, auction, short-delivery process, early settlement, tax or depository integration. Actual obligations require the applicable published schedule and broker records. The simulator uses the IST date of the paper fill.

The service replays paper commands in revision order and compares decisions, ledger postings and the account projection before calculating delivery obligations. Quantities are whole shares and money is integer paise. A partial fill has its own identifier from the paper revision and order. Settling a batch delivers buys and sells in execution order. Cost basis uses average cost and includes only the simulated book's postings. Each status and balance can be inspected separately.

- **Paper cash** includes reserved cash. Paper equity and open P&L use the original paper quotes.
- **Settled cash + receivable − payable** must equal **paper cash + dividends + signed adjustments**.
- **Settled cash + remaining settled cost** must equal **opening cash + realized settlement P&L + dividends + signed adjustments**.
- **Base settled quantity + outstanding net quantity** must match the paper position. Hypothetical split and bonus shares appear separately. Delivered quantity includes them.
- A manual dividend credits the entered rupees per delivered share. A split specifies new shares per original share. A bonus specifies additional shares per existing share. Split and bonus entries preserve total cost. Manual actions require working dates and fully delivered holdings. Fractional entitlements and repeated manual actions of the same type on the same stock and date are rejected. No entitlement changes trading marks, order limits or paper buying power.
- [Corporate actions](ENTITLEMENTS.md) adds a separate announcement and approval workflow. It freezes past eligibility and posts the approved benefit on or after its due date. Use only one workflow per benefit. A share award after selling the original lot can leave shares with zero remaining cost. A zero-cost statement row is valid only for a known holding with zero basis.

## Statement format

Use UTF-8 CSV with these exact headings, one CASH row and one line per delivered stock. Enter rupees with up to two decimal places, total holding cost rather than market value, and integer quantities. The maximum is 16 KiB.

```csv
symbol,qty,amount_inr
CASH,0,85000.00
RELIANCE,10,15000.00
```

Differences are statement minus settled book. Individual rows and differences are returned for transient review. The audit stores a request fingerprint and result counts. Statement comparisons can become stale after delivery, adjustments or corporate actions. The existing paper statement endpoint compares a separate trading balance.

Use the [Reconciliation inbox](DAILY_CLOSE.md) in Team Desk to open a tracked case instead. This explicit import keeps normalized differences, a statement fingerprint and investigation history. A regular comparison retains its original storage behavior.

## Optional end-of-day processing

Open **Daily close** in Paper Desk or Team Desk. An administrator or risk manager can turn automatic audit snapshots on or off per account with a recorded reason. The saved setting takes priority over the process default. The [daily close guide](DAILY_CLOSE.md) covers recovery, missed dates and running a single pass without a browser.

To enable an automatic audit snapshot in the current PowerShell session, run from the project directory

```powershell
$env:EDGE_EOD_AUDIT = '1'
.\PaperDesk.cmd
```

With the service running, the first eligible poll from 16:00 IST records one snapshot per account and day. The worker checks every minute. It requires a fill today or a due obligation, and skips weekends, configured holidays and dates behind a projected ledger date. A restart on the same date cannot duplicate the scheduled entry. Missed business dates are flagged for investigation. The worker never delivers trades or approves adjustments. New installations start with scheduling off. A single Python process and SQLite are sufficient.

## Local API

`GET /api/v1/posttrade` returns the latest account-scoped report. Optional `?as_of=YYYY-MM-DD` projects the known book on a later date. Each POST needs the returned `revision`, `version` and `as_of` in the JSON body, the `X-Edge-CSRF` token and a fresh `Idempotency-Key`. Reuse the same key and body for network retries.

| Path under /api/v1/posttrade | Additional JSON fields |
| --- | --- |
| /calendar | holidays as an array of ISO dates |
| /settle | None |
| /action | symbol and kind, plus amount in paise for DIVIDEND or numerator and denominator for SPLIT or BONUS |
| /statement | csv_text |
| /adjust | signed amount in paise and a reason of 5–160 characters |
| /audit | None |

The application appends versioned events in the same transaction that checks the paper revision. Stored digests link entries and help detect changes to history. Someone with database write access could rewrite the records and digests. Keep the service on loopback and retain separate backups. The entire account is replayed for a report, which suits a small personal book.

Run `python -B -m unittest tests.python.test_posttrade` for pure simulation tests. With `requirements-test.txt` installed, run `python -B -m unittest tests.python.test_posttrade_api` for concurrency, restart, scheduling, idempotency and statement checks.
