# Paper FIX clearing and net settlement

Start `PaperDesk.cmd` in demo mode, or run `python -B paper_api.py --source demo` with the Paper Desk dependencies. Open [Clearing & netting](http://127.0.0.1:8787/#clearing) for the active FIX session. [Sample.html](../Sample.html#clearing) has a read-only example. SQLite is the local default. No broker login, external data, Docker, Redis or AWS account is required.

## A five-minute exercise

1. In [FIX gateway](http://127.0.0.1:8787/#fix), log on to a fresh simulated session and send the default INFY buy. The first 40 shares fill at ₹100. The rest of the order is still working. Only the fill enters clearing.
2. Select **Clearing & netting** inside FIX. Verify ₹4,000 payable and 40 INFY receivable. Under **Settlement calendar**, optionally add the proposed due date as a closure and confirm the new due date.
3. Choose **Review batch**, then **Confirm lock**. This freezes the obligations for the earliest open date. No transfer has occurred yet.
4. Enter **50** as the delivery percentage, review the transfer and confirm. Cash falls from ₹1,00,000 to ₹98,000 and settled holdings become 20 INFY.
5. Expand **Simulate a failure**, select **Settlement outage**, review and record the failure. The two remaining obligations are unchanged. Choose **Review retry** and confirm 100% of the remainder. Expect ₹96,000 and 40 shares. Refresh or restart with the same database to verify the delivery ledger.
6. Open the FIX tab again, cancel the outstanding order and reverse the 40-share fill with **Bust trade**. The first batch remains closed. The next open cycle shows 40 shares to return and ₹4,000 to receive. Settle that batch to restore the opening balances.

A new FIX session has its own opening balance. Select an earlier session in the clearing header to finish its remaining deliveries. The primary [Settlement](SETTLEMENT.md) tab continues to use paper portfolio fills. Neither book transfers money or securities to the other.

## How the numbers work

The offline example uses fictional counterparties and a single INR settlement date. Cash uses integer paise. A positive amount is receivable by the member shown. A negative amount is payable.

| Member | INR cash | INFY |
| --- | ---: | ---: |
| Desk buys 100 at ₹100, sells 40 at ₹101 | −₹5,960 | +60 |
| Dealer A sells 100 | +₹10,000 | −100 |
| Dealer B buys 40 | −₹4,040 | +40 |
| Total | ₹0 | 0 |

The desk offsets ₹8,080 of ₹14,040 gross cash movements. After half the delivery, ₹2,980 and 30 shares remain. Each new fill uses a synthetic dealer based on the parity of the venue cursor. Corrections retain that dealer. The members demonstrate netting within one isolated simulation. Only the desk and its simulated clearing house have delivery postings. There is no cross-user netting, external clearing, tax calculation, exchange holiday feed or real delivery.

- **Trade date.** FIX sending time is converted from UTC to IST. Each open obligation is due one working day later, excluding weekends and listed closures. The paper clock can advance into the future. It cannot move backwards. A calendar change can only change closures beyond the last cutoff.
- **Netting.** Group by owner, session and date. Sum INR across all symbols. Net each security independently. The table compares the gross absolute cash changes, including amendments, to the final signed net amount. The page totals across dates are informational. Each batch locks a single date.
- **Amendments.** A trade (F) starts a chain. A correction (G) replaces the active version and a reversal (H) closes it. Each adjustment posts only its signed difference. Before lock the chain stays together. After lock, any change enters the next open cycle with the original execution reference. An order cancellation has no effect on existing fills.
- **Delivery versus payment.** Lock the earliest date first. A fully offset desk obligation closes as NETTED. Otherwise both sides of a transfer post together. A partial transfer rounds down to a whole proportional basket of shares. The remaining quantities' greatest common divisor determines the number of equal baskets. Fractions of a paise stay outstanding. A zero leg caused by rounding is rejected. A simulated failure or insufficient settled balances leaves both legs untouched. Retry against the remaining amount.
- **Reconciliation.** Effective FIX fills must equal delivered amounts plus outstanding obligations, for each security and INR. Every delivery has an opposite clearing-house leg. The current book also checks the independent FIX positions and total cash change, including cash reserved for working orders. A FIX discrepancy blocks confirmation.

The [Trade lifecycle](LIFECYCLE.md) dashboard tracks the same execution references and net settlement movements. Each source transaction appends versioned events for independent risk and delivery checks.

## Transaction boundary and recovery

Migration `0024_paper_clearing` adds a journal and a checkpoint per account, owner and FIX epoch. In team mode each workspace uses its existing database scope. Only admins and traders can operate their own simulated books. The standalone TCP peer retains its existing independent storage.

The [FIX store](../edgedesk/trading/fix_store.py) publishes drop-copy events to the [clearing store](../edgedesk/settlement/clearing_store.py) inside the same SQL transaction. A failed insertion rolls back both sides. A prior FIX session with no clearing journal is projected on read and persisted on the next FIX transaction or confirmed clearing command. Repeated FIX sequence numbers cannot create another obligation. SQLite takes the write lock before reading. PostgreSQL serializes updates on the owner’s FIX row.

Reopening a book replays each immutable event and verifies its receipt, sequence, cursor and digest. The digest detects accidental changes. It is not a digital signature. An inconsistent book fails closed. Keep the database for investigation and use an independently verified backup. Exporting a report downloads local simulation details without the CSRF token. The report is not a database backup.

## HTTP contract

| Method and path | Purpose |
| --- | --- |
| `GET /api/v1/paper/fix/clearing` | Read the current report or use `?epoch=…` for a previous session belonging to the same trader |
| `POST /api/v1/paper/fix/clearing/preview` | Calculate the proposed receipt and updated report without a write |
| `POST /api/v1/paper/fix/clearing` | Confirm the instruction against the original revision |

Both POSTs use the existing same-origin session, `X-Edge-CSRF` and `Idempotency-Key` headers. Send `epoch`, `archived` and `expected` from the original report, with `expected` set to its `revision`. Do not use the simulated revision returned by preview. The additional fields are listed below.

| Action | Inputs |
| --- | --- |
| `calendar` | `holidays` as an array of up to 128 ISO dates |
| `lock` | `due` from the first pending cycle |
| `deliver` | `batch` number, `day` and integer `percent` from 1 to 100 |
| `fail` | `batch` number, `day` and `reason` of `Settlement outage`, `Cash unavailable` or `Securities unavailable` |

An identical retry returns the original receipt and current state. A different payload under the same key, stale revision or changed session status returns 409. Invalid fields and scheduling errors return 422. An unreadable journal or unavailable database returns 503.

## Local verification

```sh
python -B -m unittest -v tests.python.test_clearing
python -B -m unittest -v tests.python.test_clearing_api tests.python.test_fix_api
node tests/js/test_clearing.cjs
```

The first suite uses the standard library. Install `requirements-test.txt` for the FastAPI integration tests. CI runs the API tests on both disposable SQLite books and isolated PostgreSQL schemas.
