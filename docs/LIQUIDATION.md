# Portfolio margin and paper liquidation

Open [Margin Centre](http://127.0.0.1:8787/#margin) after running `PaperDesk.cmd` with Python 3.11 or newer. The first launch installs the local Python dependencies. SQLite is the default. PostgreSQL is optional. No Docker, AWS, broker login or external market data is needed. [Sample.html](../Sample.html#margin) has separate read-only examples for pledged assets, three holdings and a mid-recovery deposit.

The engine only changes the current owner's simulated, long-only margin account on the demo source. It cannot route an order, debit a real balance, sell pledged collateral, or write to the paper OMS, FIX or clearing accounts. All scenarios, execution costs, marks, rules and credit limits are fictional. They do not reproduce broker or exchange margin rules.

## Run a two-step recovery

Use a fresh simulation. Each form shows a preview before confirmation. Use the offline examples to explore a second book without clearing your current one.

1. In **Liquidation**, select **Automatic after deadline**, set 100 shares per step and zero base cost. Review and confirm. A new book defaults to manual recovery.
2. In **Positions**, reserve and fill 350 INFY at ₹100. Change the mark to ₹80. The paper account now has ₹3,000 equity, ₹5,600 maintenance and a ₹7,000 initial requirement. The call needs ₹4,000 to restore initial coverage.
3. In **Liquidation**, check the first proposed 100-share reduction. Advance the simulation clock by five minutes. Leave Paper Desk running. The worker reevaluates eligible books every five seconds.
4. With no other changes, two 100-share sales at ₹80 restore initial coverage. The remaining 150 shares require ₹3,000 and free margin is zero. Open **Activity** and replay the revision before either sale. **Previous** and **Next** step through the saved decisions. **Exit replay** returns to the latest balances.
5. For an alternative outcome, open **Automatic recovery** in the offline example. A ₹1,000 deposit after the first sale means only 50 more shares are needed. The recorded example is frozen before that second sale.

Switch to **Manual only** and confirm to stop future worker steps. Already committed reductions remain in Activity. Resetting the simulation clears the current book and settings after confirmation. Earlier receipts remain available for replay. In team mode, collateral changes still go through the existing independent approval workflow. Each trader controls recovery only for their own simulated account.

## Run the portfolio comparison

Buy 100 INFY, 80 RELIANCE and 50 TCS at their original marks in a fresh simulation. Each holding is worth ₹10,000. Compare the two models in **Portfolio risk** before applying portfolio margin. A correlation of 35% and the default settings give the following values.

| Component | Classic | Portfolio |
| --- | ---: | ---: |
| Base initial margin | ₹7,500 | ₹6,000 |
| Liquidity charge | ₹150 | ₹150 |
| Initial requirement | ₹7,650 | ₹6,150 |
| Free margin | ₹2,350 | ₹3,850 |

Try correlation at 100%. The pooled exposure reaches ₹30,000 and this diversification benefit disappears. Change the per-asset credit limit to see how reduced collateral credit can offset margin savings. Applying a tighter model or collateral limit can open a call. Both model and recovery settings survive process restarts.

### Calculation rules

Amounts are integer paise. A basis point is 0.01 percentage points. The application rounds requirements up and collateral eligibility down. The screen displays rupees.

- For filled position values `v`, total value `G` and common correlation `ρ` between 0 and 1, compute `sqrt(ρ × G² + (1 − ρ) × sum(v²))`. Round up to paise and apply an 80% floor on G. This gives diversification credit for long holdings. There are no short or derivative offsets.
- Compare the initial rate on that exposure with the largest loss from the table below. Use the larger value. Maintenance compares its own rate against worst loss scaled by the maintenance-to-initial rate ratio.
- Add the full pending buy reserve, the concentration charge on filled value above the threshold per symbol and the TCS liquidity charge. A hypothetical volatility add-on in **Stress lab** increases the base rates. Position rows show standalone charges. The aggregate portfolio view explains the difference.
- In portfolio mode each collateral asset contributes at most the selected fraction of ₹15,000 after haircuts. The default is 60%, or ₹9,000 per asset. Classic margin keeps the existing ₹15,000 limit. The preview compares the change in both required margin and eligible credit.
- Each shock is an assumed price loss on filled positions only. The common price and haircut shocks in **Stress lab** remain separate what-if tests.

| Loss scenario | INFY | RELIANCE | TCS |
| --- | ---: | ---: | ---: |
| Broad sell-off | 17% | 17% | 17% |
| Technology stress | 22% | 6% | 23% |
| Energy stress | 7% | 24% | 7% |

## Worker and audit behavior

The existing call deadline remains fixed. A restricted book with automation enabled becomes eligible for the next scan. The worker runs one transaction per eligible book. It locks the book, verifies its journal, recomputes the current plan, records a receipt and updates the indexed wake time. A second worker must recheck that time under the same lock. A crash before commit rolls the whole step back. A retry after commit sees the new revision and deadline. The server resumes overdue work on restart. A recovery hold blocks writes.

1. Stale in-use prices pause automatic work until refreshed. The next step always uses current positions, cash, orders and collateral.
2. Cancel the oldest pending buy first and recalculate. If no buys remain, compare one candidate per held name. For each candidate find the smallest quantity that restores initial coverage within the step limit. Otherwise consider the maximum allowed slice.
3. Prefer a candidate that restores coverage, then positive improvement, lower execution cost per unit of margin freed and the fixed liquidity order INFY, RELIANCE, TCS. This is a deterministic one-step policy. It does not solve a global minimum-cost liquidation across multiple instruments.
4. Execute at the fictional mark. The per-share cash cost is the mark times the configured base rate multiplied by 1, 2 or 3 respectively, rounded down to paise. Deduct it once from realized P&L. Never sell more than the quantity held. Stop immediately when initial coverage is restored.
5. If no orders or holdings remain and equity is still negative at the deadline, **DEFAULTED** identifies the remaining deficit. Further automatic steps stop. No cash is invented. Add virtual cash or pledge eligible assets to recover.

A close may realize a loss already included in equity. Only the execution cost reduces equity again. Each simulated sale is a single fill. The worker uses the configured size limit to model partial reductions. It does not model a live order book or route to an exchange.

### API and verification

Use the existing [margin request and concurrency rules](MARGIN.md). Post this body to `/api/v1/paper/margin/preview` and review it before posting to `/api/v1/paper/margin`. Supply the current revision in `expected`. The controls object replaces all six values together.

```json
{
  "action": "controls",
  "expected": 0,
  "controls": {
    "portfolio": true,
    "automatic": true,
    "correlation": 3500,
    "cap_bp": 6000,
    "clip": 100,
    "cost_bp": 0
  }
}
```

Both flags require booleans. Correlation accepts 0–10,000 bp. The per-asset fraction accepts 100–10,000 bp. Step size accepts 1–1,000 whole shares. Base cost accepts 0–50 bp. The worker owns the internal deadline and liquidation commands. Clients cannot submit them.

`GET /api/v1/paper/margin?as_of=4` verifies the entire saved journal and reconstructs the fourth event using its recorded simulation time. The read-only view omits later receipts. Balances, controls, cost totals and the next proposed action reflect that revision. Replaying cannot wake the worker. The active book can continue changing. Replay time grows with the number of saved events. The existing 0025 schema and journal are reused.

The WebSocket signals revisions and the existing metrics endpoint adds `edge_margin_liquidation_steps_total`. This process counter includes committed cancellation, sale and stale-pause steps. The financial totals in the journal are separate and persist across restarts.

```sh
python -B -m unittest tests.python.test_margin_engine tests.python.test_liquidation
python -B -m unittest tests.python.test_margin_api
node tests/js/test_margin.cjs
```

The API tests use the test dependencies and an isolated database. They cover concurrent workers, interrupted writes, a second scan after restart, stale prices, historical snapshots, forged commands, approval boundaries and account isolation.
