# Paper schedules and transaction costs

For immediate orders split between simulated venues, see [Smart routing](SMART_ROUTING.md). The time-based schedules below use the single exchange.

Start **PaperDesk.cmd** for a personal account, or **TeamDesk.cmd** for an isolated team workspace. Both use the existing simulated exchange with the demo source. For a read-only walkthrough open [the offline sample](../Sample.html#algorithms).

With Python 3.11 or newer, the same personal service can run from the repository root.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

SQLite is the default. PostgreSQL works with the existing connection settings. Redis and Docker are optional. The schedule runs inside the existing exchange worker while the server is running. No exchange account, broker credentials or live order transport are involved. Back up the paper database before upgrading. This version extends the existing JSON events and account projection and needs no new SQL tables. Use a matching version of the application when replaying an account containing algorithm events.

## Walkthrough

1. Open [Execution benchmarks](http://127.0.0.1:8787/#execution-benchmark) and choose RELIANCE, a buy of eight shares, four intervals and a rising path. Set the protective limit above the displayed fictional mark. Run the comparison. Pick a method in the table to see its timeline. Export CSV records all six rows.
2. Open [Algo execution](http://127.0.0.1:8787/#algorithms). Check the side, quantity and limit. Choose TWAP and five seconds per interval. **Start paper order** reserves the whole parent in the demo account. The first child is due after five seconds. Pausing keeps the remaining reservation. Resuming starts a fresh interval. Cancelling releases the remainder and preserves earlier fills.
3. Follow the cumulative target, actual shares and transaction costs. Check child identifiers in **Execution quality**, **Paper desk** and **Trades & charges**. **Exchange recovery** can verify the same fills against the ledger.
4. Stop the server halfway through a longer order and start it again against the same paper database. Confirm the same parent continues with the next unique slot. At most one overdue interval per parent runs on a tick. The next interval starts from the actual dispatch time, so a restart, pause or busy worker can extend the schedule.

## Scheduling rules

Each parent has 2–60 intervals of 1–3,600 seconds and one protective price. Shares and prices use whole units and integer paise. Each child is an immediate-or-cancel limit order. Anything unfilled stays available to the parent until the final slot. A zero-size interval appears in the timeline without a ticket. An incomplete parent closes as cancelled with the actual filled quantity and reason.

| Method | How a child is sized |
| --- | --- |
| TWAP | Divide the total quantity evenly over time using cumulative integer targets. Carry rounding and unfilled shares forward. |
| VWAP | Freeze a volume profile at submission. Bin the last four times the number of slots of simulated flow observations. With fewer than one observation per slot or no eligible volume, show a synthetic U-curve. The profile is a scenario assumption, independent of the fill VWAP metric. |
| POV | Cap cumulative executions at the requested percentage of observed external shares. Exclude all customer prints and volume during a pause. A participation cap can leave shares unfilled. |
| Iceberg | Send at most the selected clip per interval. Unreleased shares stay private. This models periodic IOC clips without a resting displayed peak. |
| Adaptive | Use available size at the best eligible external price, capped at twice the rounded-up typical clip. The final interval attempts the remainder. The chart uses the even schedule as reference. |

The engine checks the complete parent against the existing order and portfolio limits. A buy reserves cash at the limit. A sale locks available shares. Each fill consumes the parent's reservation and posts under the child ID. Price improvement returns cash to the account. The parent summarizes child fills, so only children contribute executed shares and cash to the reconciliation totals. A halt cancels pending parents, including paused ones. Existing daily loss and limit checks remain active. A permanent rejection such as a self-cross closes the remainder. Storage failures roll back the entire tick for retry.

## Reproducible comparisons

An immediate order crosses the independent external queue at time zero. For each subsequent interval the simulation builds a common synthetic queue using the existing matcher and applies identical fictional flow before taking a snapshot. A flat path holds the reference mark, while rising and falling paths move it by five paise per interval within price bounds. Every strategy sees the same snapshots and final mark. POV sees only volume already printed. Each comparison uses standalone daily fee estimates and assumes sufficient capital or shares. It does not modify the account, simulate persistent price impact, predict returns or guarantee fills. Compare fill rates alongside costs. A small shortfall can accompany a large unfilled remainder.

## Parent transaction cost analysis

A buy uses a positive sign and a sale a negative sign. The decision benchmark is the independent midpoint when the parent was created. Child arrival midpoints are observed before matching. Amounts ending in `2` are doubled paise so half-paise midpoints remain exact. Positive signed costs are adverse.

- Timing cost sums signed child fill quantity times the difference between child arrival midpoint and parent decision midpoint.
- Trading cost sums signed quantity times the difference between fill price and child arrival midpoint.
- Execution cost compares all actual fills with the parent decision midpoint. Slippage divides this by the decision value of filled shares.
- Opportunity cost uses the remaining parent shares once, valued at the signed difference between the closing paper mark and the decision midpoint.
- Shortfall combines execution cost, opportunity cost and estimated fees. Its basis-point denominator is the original target at the decision midpoint. Missing benchmarks and open orders have no final shortfall. A missing child midpoint suppresses the timing and trading split.
- Actual paper executions reuse the day-level [charge allocation](TRADE_RECONCILIATION.md) from the current settings. New fills and fee changes can revise an estimate. Estimation creates no ledger postings. The existing per-ticket report counts each attempted IOC separately. Use the parent report to evaluate retries.

## API and failure boundaries

The prefix is `/api/v1/paper/algorithms`. Use the demo source, a permitted account and the usual same-origin CSRF header on POST. All prices in JSON use paise. The server derives observations and child instructions. Account scope comes from the host workspace.

| Request | Purpose |
| --- | --- |
| GET `?symbol=INFY` | List parents, schedules, remaining resources, fee version and costs. Send the last revision and settings version as `since` and `settings` to avoid replay on idle polls. |
| POST to the prefix | Start a parent order. Requires a new `Idempotency-Key` for each intent. |
| POST `/control` | Send `{"parent_id":1,"op":"pause"}`, `resume` or `cancel` with an idempotency key. |
| POST `/benchmark` | Send the same schedule and add `"path":"FLAT"`, `"RISE"` or `"FALL"` to run the six-way comparison. |

Example parent request

```json
{"symbol":"INFY","side":"BUY","strategy":"TWAP","price":148051,"qty":8,"slots":4,"interval":5,"participation":20,"clip":2}
```

Team book readers can view reports and compare scenarios. Only admins and traders can submit or control schedules. API keys keep their existing read scopes. Each workspace may have up to 12 active or paused parents per paper account.

The account row lock on PostgreSQL or immediate transaction on SQLite serializes updates. A stable key includes the parent ID and slot in the account's event namespace. The scheduled decision, order, ledger, exchange events, account projection and outbox commit in one transaction. Replaying history uses captured inputs. It never sends a new order. The scheduler shares the exchange's single-process operating model.

Run the focused tests after installing `requirements-test.txt` in a test environment.

```sh
python -B -m unittest -v tests.python.test_algorithms
python -B -m edgedesk.diagnostics.check_schedule
node tests/js/test_algorithms.cjs
```

For an interview demonstration, run the second command. It uses a fresh temporary database, terminates a subprocess immediately after the second slice commits, retries at the same clock time, then finishes the schedule. A successful run reports four unique child IDs, eight filled shares, one net purchase debit and a balanced replay. No existing paper account is opened.
