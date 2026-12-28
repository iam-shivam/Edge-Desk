# Paper execution quality

For scheduled paper orders, use [the parent transaction cost report](ALGORITHMIC_EXECUTION.md) to measure one decision across all child attempts. The ticket list below shows each child separately.

Start **PaperDesk.cmd** or **TeamDesk.cmd**, submit a few small tickets through [Market depth](MARKET_DEPTH.md) and open [Execution quality](http://127.0.0.1:8787/#execution-quality). The dashboard covers recorded exchange tickets for the selected symbol and side. Orders from the original single-quote simulator have no independent two-sided arrival book and stay out of this report. The screen reads existing records and never changes holdings or posts fees.

**Try a partial fill.** Choose a limit buy at the best ask, select IOC and request more shares than that level displays, within your account limits. The simulated queue can change between the estimate and submission. When a remainder is cancelled, inspect the order's fill references, fee estimate and missed-share cost. Compare the references with [Trades & charges](TRADE_RECONCILIATION.md).

## Measurement choices

This model uses the execution and opportunity cost concepts in [CFA Institute's Trade Strategy and Execution](https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/trade-strategy-execution) and the midpoint convention illustrated by the [SEC's discussion of effective spreads](https://www.sec.gov/reports/report-practice-preferencing). The benchmarks below are simulator assumptions. This report makes no assertion about actual exchange fills or regulatory compliance.

The customer submits directly to the simulated matcher, so the arrival midpoint also serves as the decision price. There is no separately observed decision delay. The benchmark excludes the customer's own resting orders. Missing or one-sided quotes produce an unavailable benchmark. A positive signed cost is adverse to the customer. Negative cost is an improvement.

| Measure | Calculation |
| --- | --- |
| Fill ratio | Total shares executed divided by shares requested on accepted tickets. Rejected instructions have their own count. |
| Fill VWAP | Total consideration divided by executed shares. This is the weighted price of the selected customer's fills. |
| Arrival midpoint | Half the sum of the best independent bid and ask immediately before matching. The calculation retains half-paise precision. |
| Execution cost | Signed difference between actual consideration and filled quantity valued at the arrival midpoint. The sign is +1 for a buy and −1 for a sell. |
| Slippage in basis points | Execution cost divided by filled arrival value, multiplied by 10,000. Portfolio totals weight by benchmark value. |
| Effective spread | Twice the signed slippage, in basis points. |
| Time to first fill | First fill event time minus the order timestamp. An immediate fill in the submission transaction is zero. This is simulated waiting time, not a server latency measurement. |
| Opportunity cost | Unfilled cancelled shares times the signed difference between the cancellation paper mark and the arrival midpoint. |
| Estimated implementation shortfall | Execution cost plus opportunity cost and estimated charges for eligible closed orders. |

Open orders have provisional fill statistics but no final shortfall. A replacement is a new ticket with a new arrival benchmark. The replaced ticket retains its actual execution cost and fees. Its superseded remainder has no opportunity charge. Requested volume counts both submissions. Legacy cancellations without a recorded exit mark and orders missing a benchmark are excluded from the aggregate shortfall. The screen shows its coverage explicitly.

For example, a buy order for 100 shares has an arrival midpoint of ₹100. If 80 shares fill at ₹100 and 20 at ₹101, the execution value is ₹10,020. The fill VWAP is ₹100.20 and the slippage is 20 basis points. With no missed shares the shortfall is ₹20 plus estimated charges. A sale at the same prices has a favourable execution cost of ₹20 before charges.

## Data and API

The service replays the account and validates postings before reporting. Execution quantity and value must agree with the recorded order. The existing [charge calculator](CHARGES.md) runs on all paper executions for each trading date before applying the symbol and side filter. The screen uses the current settings version to estimate historical costs, so changing a schedule can change the estimates. Ledger balances are unaffected.

Use `GET /api/v1/paper/execution-quality?symbol=INFY&side=BUY` within the selected paper account. Omit `side` for both directions. Team access follows the book-reader policy. Amounts in the API use paise. Fields ending in `2` are doubled paise. Fields ending in `_bps` use basis points and `first_ms` uses milliseconds. Unavailable values are null. The dashboard's **Export CSV** converts money to rupees, uses one row per accepted order and leaves missing metrics blank.

[Offline example](../Sample.html#execution-quality) · [Exchange recovery](EXCHANGE_RECOVERY.md) · [Calculation code](../edgedesk/trading/execution_quality.py)
