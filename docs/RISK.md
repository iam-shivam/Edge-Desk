# Phase 3E · portfolio risk and worker recovery

Open **PaperDesk.cmd**, then [Portfolio risk](http://127.0.0.1:8787/#risk). One Python process starts FastAPI and a background thread. SQLite is the default store. PostgreSQL can run directly. Redis and Docker are optional. The risk worker needs neither a broker login nor an external queue.

**Sample.html** includes two fictional, precomputed reports. The original research server also shows examples. Only the local Paper Desk API stores private versions or runs background calculations. Positions and scenarios never submit or alter orders.

[Margin Centre](MARGIN.md) models a separate fictional margin account. The [portfolio margin model](LIQUIDATION.md) in Margin Centre uses its own synthetic scenarios. Portfolio risk snapshots in the separate risk dashboard remain research reports and do not feed collateral balances.

## Try it

1. Inspect **Example · Equity basket**, then **Example · NIFTY iron condor**. Use **Positions** to check net sensitivities and the contribution of each holding to a selected shock. The examples are independent of your saved portfolios.
2. Select **+ Equity portfolio**. Enter a name, uninvested cash, costs and long-only holdings. The editor suggests a mark from the daily study where available. Replace it with your intended scenario mark. Wait for the daily history to finish loading before saving if you want historical risk. **Save & calculate** creates version 1. **Jobs** shows the worker and the most recent 50 jobs.
3. Use **Run new scenario** to change assumptions while preserving the original positions, quote clock and calibration history. Saving appends a version. Use the version arrows to compare reports. **Edit holdings** takes a fresh manual snapshot. An edit based on an outdated version is rejected.
4. In **Paper desk**, create a simulated fill. Use **Review holdings in Portfolio risk** to inspect the current revision and save it. **Refresh holdings** captures the next revision you review. This is an explicit snapshot, with no continuous syncing. Prices convert from paise to rupees. Average entry uses the entire position cost. Cash includes open-order reserves. Only filled holdings contribute market exposure. Non-demo snapshots require fresh completed bars.
5. In **Derivatives lab → Strategy payoff**, choose quoted strikes with reliable IV, set entries, quantities and units per quantity, then click **Review in Portfolio risk**. Enter uninvested cash after premiums, before the separate total cost. Add stocks if desired. Check source, signed quantities, rates and dates. The save persists the selected leg data, including any selected CSV-derived marks. It never stores the original CSV or the rest of the chain.

**Privacy.** The default database is `local/paperdesk.sqlite3`. The app applies additive Alembic migration `0002_risk` at startup. Back up an existing database with the server stopped before upgrading. PostgreSQL uses the same schema. Account namespaces follow the selected feed. A single user can access every portfolio in the current namespace. This is a local service, without multi-user authentication. Keep the database, sidecar files, statement data and tokens private. The two HTML reports and general dashboard state contain only fictional risk examples. Saved versions persist until the database is retired. There is no automatic deletion, cloud sync or public report upload.

## How to read a report

**Valuation.** Net asset value equals cash less one-time costs plus the signed market value of all legs. Entry P&L also deducts those costs once. Cash is a balance after purchases or premiums. For example, buying two shares at ₹100 from ₹1,000 leaves ₹800 before costs. Enter ₹800 and the two shares. Gross concentration uses absolute marked position values. It excludes cash and does not estimate margin or derivative notional.

**Repricing.** The custom scenario shifts all spots by a common percentage, annualized IV by percentage points and the clock by calendar days. The instant grid holds time fixed. The engine reprices each European option with its own IV using [the pricing model](DERIVATIVES.md). It holds the shocked spot constant through any intervening expiry, then carries intrinsic value as cash without interest. A non-positive shocked IV on an unexpired contract makes that scenario unavailable. Positions show scenario P&L relative to the saved mark and Greeks aggregated by underlying. Changing a premium changes entry P&L, while the base model uses the stored IV. Negative or zero base NAV suppresses percentage changes.

**Historical loss.** Equity-only snapshots require 253 common positive adjusted closes. The research worker excludes windows with known alignment gaps and only includes completed observations through the snapshot time. It stores exactly the held series with the version. Demo histories are fictional. Public histories are adjusted daily prices and may be delayed. The dates in the report matter. If valid history is missing, the report explains the gap. Create a fresh version once prices are available. Replaying frozen inputs cannot fill a historical gap.

For each of the 252 joint daily observations the engine multiplies each current position value by its historical simple return and negates the sum to obtain a loss. VaR uses the nearest-rank empirical loss quantile. Expected shortfall (CVaR) averages the exact worst 5% or 1% of losses, splitting the boundary observation. This leaves only 2.52 observations in the 99% tail. Both numbers are signed rupee losses and can be negative for gains. See [BIS on historical simulation](https://www.bis.org/publ/bcbsc224.pdf) and [Acerbi and Tasche on expected shortfall](https://arxiv.org/abs/cond-mat/0104295).

**Drawdown.** The historical path uses a constant quantity of each asset with adjusted prices rescaled to its saved mark, plus fixed cash less costs. Drawdown measures declines from the running peak. This hypothetical path excludes historical trading activity. The engine suppresses historical metrics for any portfolio containing options until suitable option histories exist. No scenario estimates its own probability or the broker's required collateral.

## Durable processing

```text
POST portfolio + request key
  └─ SQL transaction / account lock
       ├─ immutable portfolio version + frozen market inputs
       └─ unique job for that version
             ↓
    claim due row → calculate outside SQL → publish report and completion together
             ↓                                 ↑
    failed attempt → delayed retry ────────────┘
    exhausted attempts → dead letter → manual requeue
```

- The user request fingerprint is recorded before market data is added. Repeating a key with the same intent returns the original receipt, including after a lost response or price change. Reusing a key for a different intent returns HTTP 409. Portfolio updates check the expected version. A fresh paper import checks its reviewed ledger revision under the account lock.
- SQLite uses short write transactions. PostgreSQL locks the account when saving and skips locked jobs when claiming. Each claim has a unique token and a 30-second lease. Only its current, unexpired owner can publish. An interrupted calculation may run again. A shared version/job identity permits only one completed result slot.
- Calculation failures wait one second, then two, before retry. The third failure leaves a dead letter. An expired lease consumes an attempt. If a job has no remaining attempts it stays failed until explicitly retried. Requeueing resets the attempt counter on the same snapshot and increments cumulative retries. **Jobs → Failed only** exposes old failures even if newer jobs have completed.
- The dashboard shows queue age, worker thread status, attempts, retries and reclaimed leases. A running thread does not guarantee that an individual report is healthy. Inspect status and age together. The API never returns raw exception details from failed calculations.
- All workers here are local threads. SQL holds durable work and results. Redis remains an optional mirror for the existing live tape. This phase adds no live broker execution or external notifications.

## Local API

All routes are relative to `/api/v1/risk`. The loopback host and same-origin protections apply to these routes. Send JSON and the current `X-Edge-CSRF` value for POSTs. The portfolio submission also needs an `Idempotency-Key` (1–96 letters, digits, underscores or hyphens). Never log the CSRF token.

| Method | Path | Result |
| --- | --- | --- |
| GET | base path | CSRF, storage, worker state, queue metrics, portfolios and recent jobs. Use `?dead_only=true` to filter job rows. |
| POST | `/portfolios` | HTTP 202 with portfolio ID, immutable version and job ID. |
| GET | `/portfolios/1?version=1` | Snapshot assumptions and report when done. Omit the version for latest. Raw calibration prices stay in SQL. |
| POST | `/retry` | Send `{"job_id":1}` for a dead job. Other states return 409. |

New manual portfolio example

```json
{
  "name": "Two-stock simulation",
  "origin": "manual",
  "cash": 9500,
  "costs": 0,
  "positions": [
    {"kind":"EQ","symbol":"RELIANCE","units":20,"entry":1400,"spot":1450},
    {"kind":"EQ","symbol":"INFY","units":1,"entry":1500,"spot":1720}
  ],
  "shock": {"spot_pct":-5,"iv_pp":0,"days":0}
}
```

For an unchanged book and a new scenario, use `origin: replay`, the name, portfolio ID, expected version and shock only. Use a new request key. For a paper capture, use `origin: paper` and `paper_revision` from the reviewed account. Strategy payloads include the quote source, a timezone-aware ISO timestamp and fully specified legs. See [the route models](../edgedesk/risk/risk_api.py) and [API tests](../tests/python/test_risk_api.py).

## Verify failure recovery

Run from Edge Desk in the Paper Desk Python environment. The demonstration creates a disposable SQLite database. It terminates only its own child process between calculation and committing the report. It checks that an active lease cannot be stolen, simulates time advancing 31 seconds, restarts the worker and compares every saved result with an independent rerun of the same engine. It also verifies an unchanged paper ledger. Use `--count 12` for a quick run or omit it for 500 versions.

```powershell
.\.venv\Scripts\python.exe -B check_recovery.py --count 12
.\.venv\Scripts\python.exe -B check_recovery.py
```

Run `python -B -m unittest tests.python.test_risk_engine tests.python.test_risk_store tests.python.test_risk_api` after installing `requirements-test.txt`. PostgreSQL tests use the dedicated disposable test schema settings described by the [workflow](../.github/workflows/tests.yml). Never point integration tests at a production database.
