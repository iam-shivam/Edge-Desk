# Portfolio NAV and performance attribution

Open **PaperDesk.cmd** or **TeamDesk.cmd** and choose [Portfolio NAV](http://127.0.0.1:8787/#nav). NAV here means the gross value of the whole paper portfolio in INR. Edge Desk has no fund units or investor subscriptions. Brokerage and tax [estimates](CHARGES.md) are separate from booked transactions and do not reduce this NAV.

## Value a portfolio

1. Place a simulated order and check that it filled. In **Portfolio NAV**, review settled cash, outstanding cash and the number of shares exposed to each price.
2. Check the price source and date. Supply manual marks where needed. Use rupees in the dashboard and integer paise in Python or JSON. Prices must be between ₹0.01 and ₹10,00,000. A manual mark affects only this valuation. It never changes paper quotes or triggers orders.
3. Preview the valuation. Resolve missing prices and unposted share entitlements before saving. A blank valuation indicates incomplete inputs. Closed positions retain their performance contributions and need no price.
4. Save a snapshot for the current IST date. In Team Desk administrators and risk managers may save. Traders and auditors can inspect valuations. Historical snapshots remain attached to their original account.
5. Save a corrected mark on the same day to supersede the chart point. The original record remains available by ID. The period starts from the last saved **earlier** date, so repeated previews and same-day corrections do not compound. A new preview starts from the paper quotes. Select a saved valuation to inspect its original marks.

## Reconcile the balances

The [calculator](../edgedesk/settlement/portfolio_nav.py) checks a replayed [settlement report](SETTLEMENT.md). It values the following amounts in integer paise.

| Component | Calculation |
| --- | --- |
| Net cash | Settled cash plus outstanding sale proceeds minus outstanding purchase obligations |
| Shares exposed to the mark | Delivered shares plus pending purchases minus pending sales, including credited split and bonus shares exactly once |
| Market value | Sum of quantity times valuation price across symbols |
| Dividend receivable | Frozen or approved cash entitlements through the valuation date that have not been posted |
| Gross NAV | Net cash plus market value plus dividend receivable |
| Cumulative investment P&L | Gross NAV minus opening capital minus signed cash adjustments |

A trade changes exposure when it fills. Moving an outstanding sale into settled cash does not create a second gain. Moving a recognized dividend from receivables into cash does not create a second dividend. Reserved cash remains part of the portfolio.

For example, a ₹1,00,000 account buys 100 shares at ₹100. Before settlement it has ₹1,00,000 settled cash, a ₹10,000 payable and ₹10,000 of stock. After settlement it has ₹90,000 cash and ₹10,000 of stock. Both valuations equal ₹1,00,000.

A frozen ₹5 dividend on all 100 shares adds ₹500 to receivables. Selling 40 shares after the record date at ₹100 leaves ₹94,000 net cash, ₹6,000 of stock and ₹500 due. On payment the ₹500 moves to settled cash and gross NAV remains ₹1,00,500. This example assumes constant prices and no other events.

## Prices and entitlements

- The simulation labels demo prices and warns when carrying an older or undated simulated mark. A scanner quote must cover the valuation date in IST and pass the scanner freshness check. A future or unusable timestamp needs a manual price.
- After a split or bonus, provide a price reflecting the new number of shares. A frozen or approved share credit awaiting posting blocks a complete valuation. Crediting shares preserves total cost. The trading simulator continues to track its original tradable quantities separately.
- Scheduled, ineligible, cancelled and under-review announcements do not accrue. Review outstanding notices on [Corporate actions](ENTITLEMENTS.md). A potential duplicate between a manual dividend and a pending credit for the same symbol blocks saving until investigated.
- The service blocks snapshots of a future-dated settlement projection. It rejects stale book, announcement or valuation versions. Refresh before issuing a new instruction. Retrying the original request key with the same payload returns the saved snapshot.

## Read the performance figures

Each period spans two valuation points, which may be several days apart. The first uses opening capital. The model treats signed settlement adjustments as external transfers at the **end** of the period. A correction that represents investment income or an intraperiod deposit can distort this approximation.

- Period P&L equals closing NAV minus opening NAV minus net external flow.
- Period return is period P&L divided by opening NAV. The linked index starts at 100 and multiplies each period's unrounded growth factor. A 10% rise followed by a 10% fall ends at 99, a cumulative return of −1%.
- Drawdown compares that index with its running peak. Maximum drawdown is the lowest observed percentage including the opening point. The example ends 10% below its peak. The series samples saved dates only and cannot measure intraday declines.
- Zero or negative opening NAV gives no percentage return. The linked series becomes unavailable across an undefined base. Paise amounts still reconcile. Amounts outside the browser's exact integer range are rejected.
- For each symbol, realized gains equal cumulative sale proceeds minus purchases plus remaining average cost. Unrealized gains equal marked value minus remaining cost. Price P&L combines the changes in both. Income measures the change in paid dividends plus outstanding dividend rights.
- Each symbol's period P&L divided by opening portfolio NAV is its contribution in percentage points. All symbol gains must add to period P&L before display rounding. This is absolute attribution without a benchmark.

## Verify locally

Run from the project root. The calculation tests need only the Python standard library. The SQL tests use the optional paper service dependencies and a disposable database.

```sh
python -B -m unittest -v tests.python.test_portfolio_nav
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_nav_store
```

SQLite works locally without Docker. The same snapshot tests can run against a disposable PostgreSQL database under the project's integration-test configuration.
