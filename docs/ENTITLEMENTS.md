# Paper corporate actions and record-date entitlements

Use [Corporate actions](http://127.0.0.1:8787/#corporate-actions) to model a cash dividend, a bonus issue or a forward split. Confirm the terms against the source notice before use. These calculations model one paper account and make no broker, exchange or bank requests. A research notice with only an ex-date, type and description cannot establish a payment amount or record date.

## Prepare the terms

See the [NSE overview of dividends, bonus issues and splits](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/Corporate_Action_Dividends_Bonus_splits_etc.pdf) for terminology. Check the issuer notice for the actual dates and terms. This simulator uses its own settlement history and 16:00 IST cutoff. The [end-to-end walkthrough](ASSET_SERVICING.md) covers scheduling, discrepancy review and recovery.

Use the manual form or import a UTF-8 CSV with this exact header. The following examples are fictional.

```csv
reference,symbol,kind,announcement_date,ex_date,record_date,payment_date,amount_inr,numerator,denominator
RELIANCE-DIV-01,RELIANCE,DIVIDEND,2025-02-10,2025-02-14,2025-02-14,2025-02-21,5.00,,
INFY-BONUS-01,INFY,BONUS,2025-02-10,2025-02-14,2025-02-14,2025-02-21,,1,2
TCS-SPLIT-01,TCS,SPLIT,2025-02-10,2025-02-14,2025-02-14,2025-02-21,,3,2
```

- Use one reference per announcement. A reference takes 1–48 ASCII letters, digits, underscores or hyphens. References are normalized to uppercase. Keep the same reference when amending the terms. Store versions and approval decisions are separate from the CSV.
- Use a symbol from the current paper watchlist. The engine normalizes symbols and action types to uppercase.
- Enter all four dates in YYYY-MM-DD format, in order, from 1900 through 9998. Dates can coincide. Payment date means the simulated cash payment or share credit date.
- A dividend requires rupees per share from ₹0.01 to ₹1,000,000 inclusive, with at most two decimals. Leave the ratio blank. Amounts in Python and JSON are integer paise.
- For a bonus, the ratio specifies additional shares per existing shares. For a forward split, it specifies total shares after the split per existing shares. Both components must be integers from 1 to 10,000 and a split must increase the share count. Leave the cash amount blank.
- Import up to 100 announcements and 64 KiB at once. Keep each row on one line. Malformed rows or duplicate references invalidate the entire file.

## How the snapshot works

The engine starts with the [verified settlement report](SETTLEMENT.md). It reconstructs the record-date balance from delivered purchases minus delivered sales, plus eligible earlier share credits. The date of each delivery is the effective settlement date recorded in the book. A later sale cannot reduce a past dividend, and a later purchase cannot increase it. Rechecking a reference excludes that action's own share credit.

For example, suppose 100 shares were delivered by 14 February, then 40 were sold and delivered before 21 February. The paper dividend at ₹5 per eligible share remains ₹500. If a statement shows ₹450, the shortfall is ₹50. A 1-for-2 bonus on the original 100 shares would add 50 shares. A 3-for-2 split on those shares would also add 50.

## Freeze and review

1. Import the announcement. An unchanged reference and identical terms reuse the existing item. Amend it to change terms. Only one active action can use the same symbol, type and record date.
2. At 16:00 IST on the record date, or the next time processing runs, the service can freeze the historical balance. For past record dates it evaluates eligibility during import. Check the share count and benefit before approving.
3. In Team Desk, a risk manager or administrator other than the person who submitted the current terms approves the benefit. In personal mode the same person can review and approve. Amending the terms requires a new decision. An approved action can be returned for review before posting.
4. An approved benefit is due on the payment date or the next available working day. Compare the paper posting to an independent reported credit, and follow any discrepancy in the team [Reconciliation inbox](http://127.0.0.1:8787/#cases). Recorded payments stay in the historical settlement book.

The [calculation module](../edgedesk/settlement/entitlements.py) reads an explicit date from the report, without using the system clock. The table lists its four calculation outcomes.

| Calculation | Meaning |
| --- | --- |
| `scheduled` | The record date is still ahead. |
| `ineligible` | No delivered holding existed on the record date. |
| `review` | An audit, date, delivery, fraction, limit or changed-evidence issue requires investigation. |
| `eligible` | The record-date quantity and estimated benefit are available for the service to review or post. |

Only an eligible result provides a nonzero benefit. A purchase or sale due after the record date has no effect on that date's balance. A delivery due by the record date that was still incomplete then, even if completed later, requires review. A future-dated projection cannot establish eligibility. Corrected historical data that changes a frozen balance or benefit also requires review.

The calculation preserves the exact fractional remainder. For 101 eligible shares and a 1-for-2 bonus, it reports a one-half share fraction and blocks the entire posting. The model never rounds away the half share or generates a cash substitute. It also blocks projected holdings above 100 million shares or a single dividend above 1 trillion paise. These are simulation limits.

## Reproduce the calculation

From the project root run `python -B -m unittest -v tests.python.test_entitlements`. These checks use the standard library, synthetic terms and local settlement fixtures. No database, broker login or Docker is needed.
