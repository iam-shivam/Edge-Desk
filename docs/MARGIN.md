# Margin Centre

[Open the read-only example](../Sample.html#margin) or start `PaperDesk.cmd` and visit [Margin Centre](http://127.0.0.1:8787/#margin). With the Paper Desk requirements installed, `python -B paper_api.py --source demo` starts the same personal dashboard. SQLite is the default. PostgreSQL can run locally. Docker, cloud credentials, Redis and a broker login are unnecessary.

All prices, inventory, capital and risk rules here are fictional. This is a separate long-only simulation. The existing paper OMS still reserves the full cash value of a buy. Margin Centre can only reduce its own simulated positions. It cannot send orders, move real securities or withdraw money. See the [portfolio margin and automatic liquidation guide](LIQUIDATION.md) for opt-in models, recovery and historical replay.

Open [Trade lifecycle](LIFECYCLE.md) for an automatically updated view of FIX exposure and delivery progress. This separate practice account still takes a one-time snapshot only.

## Exercise a margin call

Use a fresh margin account. **Reset simulation** starts over after confirmation and retains the activity history. Every change has a review screen. **Refresh** reloads stored data. **Confirm all marks** explicitly accepts the five current simulated prices for another 15 minutes.

| Action | What to check |
| --- | --- |
| Reserve 350 INFY at the default ₹100 | Capital ₹10,000, order reserve ₹8,750, free ₹1,250 and a utilization warning |
| Fill all 350 | Position value ₹35,000, maintenance ₹7,000, order reserve zero |
| Change the INFY mark to ₹80 | Unrealized loss ₹7,000, equity ₹3,000, maintenance ₹5,600 and initial requirement ₹7,000 |
| Open Activity | A ₹2,600 maintenance deficit has opened a call. Restoring initial coverage needs ₹4,000. |
| Advance the simulation by five minutes | The open call becomes RESTRICTED. The server also processes real elapsed deadlines while the app runs. |
| Under Collateral pledge 50 GILT | ₹5,000 of inventory with a 10% haircut adds ₹4,500 eligible credit. Equity reaches ₹7,500 and free margin reaches ₹500. |
| Try releasing 10 units | The ₹900 credit reduction would leave a deficit. The preview is rejected and inventory remains pledged. |
| Raise the GILT haircut to 70% | Credit drops to ₹1,500 and a new call opens. Add virtual cash to restore coverage. |
| Move the Stress lab sliders | Compare hypothetical equity, requirements and shortfall. The saved revision and positions stay unchanged. |

## Team approvals

In personal mode **Confirm simulation** applies the reviewed instruction immediately. In `TeamDesk.cmd`, collateral pledges, releases and haircut changes use **Request approval**. A different administrator or risk officer must approve the proposal in **Approvals**. The reviewer sees the asset, mark, before and after units, haircut, and eligible credit. The transaction targets the maker's book, with no transfer to the reviewer. Other traders cannot see those requests.

Team clients post the reviewed collateral instruction to `/api/v1/approvals` with operation `margin`, its payload and the original margin revision. Direct collateral commits are refused. A changed book, invalid mark or outdated proposal requires fresh review. The approval decision, collateral event and notification outbox update commit together. Existing approval cancellation and rejection flows still apply. The simulation's price, funding, reset and risk policy controls remain local exercises for the book owner.

## Sources and balances

- **Independent trades.** Reserve a quantity at the current mark. Fill some or all of the remainder manually. Cancel an open balance or sell held units at the current mark. Average cost is allocated in integer paise with the residual on the final sale. Realized and unrealized P&L both affect equity. Changing a mark also reprices working orders.
- **Copy FIX positions.** On a fresh margin book choose **Copy FIX positions** after a fill in the demo FIX gateway. The server checks the owner, epoch, FIX revision, journal and reconciliation. Only filled quantities, cost and current risk marks enter the simulation. This one-time snapshot excludes broker cash, prior realized P&L, working orders and settlement obligations. Check the FIX revision shown on Positions. Subsequent edits are independent. Start a new margin simulation to import again.
- **Inventory.** The virtual book starts with 100 GILT and 200 ETF units, separate from trading positions. In classic mode, credit equals pledged quantity times the current mark times one minus the asset haircut, rounded down to paise. Eligible credit is capped at ₹15,000 per asset. The initial haircuts are 10% and 25%. A pledge changes credit without changing virtual cash. A release must leave full initial coverage.
- **Marks.** The demo has no external pricing connection. Simulated price changes recalculate balances immediately. Stale in-use marks block increased exposure and releases. A close requires a fresh mark for that position. Cancelling reservations, adding cash and confirming prices remain available. The simulation clock follows real seconds plus any time advanced manually. The day boundary is IST.

## Margin model

All API amounts use integer paise and rates use basis points. On the dashboard enter rupees and percentages. The default initial rate is 25%, maintenance is 20%, and warning usage is 80%. The default TCS liquidity surcharge is 1.5 percentage points. A 5% concentration charge applies to each symbol’s value above ₹50,000. Policy edits are per trader and preserve an existing call's deadline.

1. For each symbol calculate initial margin on the current value of holdings plus open buy quantities, including applicable add-ons. Round charges up. The difference from the holdings-only requirement is the order reserve.
2. Maintenance equals the requirement on filled holdings at the maintenance rate plus the full order reserve. Margin equity equals capital plus realized P&L, unrealized P&L and eligible credit. Available margin is equity less initial margin. The buying power estimate uses the base rate. The server checks actual charges before accepting an order.
3. A maintenance deficit opens a call. New reservations, fills and releases are blocked until initial coverage is restored. A call still open at its deadline becomes restricted and an activity event records escalation. Automatic liquidation is off by default. When enabled in Liquidation, the worker can cancel simulated orders and reduce simulated holdings after the call deadline. Cancelling, reducing, funding or adding eligible collateral can resolve a call. The simulation records RECOVERED until the next change.
4. In Stress lab, a common price shock reprices all equities and pledged assets. A volatility add-on increases margin rates by the selected percentage points. A haircut shock reduces eligible collateral. These are hypothetical sensitivities with no probabilities or exchange calibration.

## Persistence and API

Migration `0025_margin_collateral` adds one journal and a revision checkpoint per account and owner. Team mode uses the workspace database scope and restricts access to each signed-in administrator or trader's own book. The demo-source check applies to HTTP and WebSocket requests. Recovery holds block writes.

- `GET /api/v1/paper/margin` returns balances, risk state, policy, collateral, latest 50 receipts, revision and stress results. Use `before` with the previous page's `next_before` for older receipts. The optional `shock`, `volatility` and `haircut` query fields use basis points. Export report saves the visible report and current history page without the CSRF token.
- `POST /api/v1/paper/margin/preview` evaluates an instruction against a detached state. `POST /api/v1/paper/margin` applies the same body to the original revision. Both require the session's `X-Edge-CSRF` and `Idempotency-Key` headers. Use the original `expected` revision. Retry a failed commit with the same key and identical payload. A stale revision or conflicting retry returns 409. A limit violation returns 422.
- `WS /ws/v1/margin` is a read-only revision stream with periodic session revalidation. It carries no holdings or tokens. The dashboard fetches authorized balances when the revision changes and flags drafts for refresh. A disconnected dashboard polls the same API.
- The existing metrics endpoint reports `edge_margin_worker_up`, `edge_margin_liquidation_steps_total`, `edge_margin_escalations_total` and `edge_margin_errors_total`. The worker checks indexed deadlines every five seconds. Closing and reopening Paper Desk resumes outstanding calls.

SQLite takes its write lock before reading. PostgreSQL locks the account and owner row. Receipt, request key, deadline and revision commit together. Reads replay the event history and compare receipts and a chained digest to the checkpoint. This detects accidental divergence and does not provide cryptographic authentication. Replay time grows with history length. Use disposable local data for tests.

## Verification

```sh
python -B -m unittest -v tests.python.test_margin_engine
python -B -m unittest -v tests.python.test_margin_api
node tests/js/test_margin.cjs
```

Install `requirements-test.txt` for the API suite. CI also runs the API tests on isolated PostgreSQL schemas. The browser exercise above uses only fictional data in the selected paper workspace.
