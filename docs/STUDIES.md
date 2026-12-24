# Walk-forward studies and experiment tracking

Run **PaperDesk.cmd** on Windows with Python 3.11 or newer, or install `requirements.txt` in a virtual environment and run `python -B paper_api.py --source demo`. The default service uses one FastAPI process and a local SQLite file. No broker login or Docker service is required. Shut down the service and back up existing data before the first upgrade. The application applies additive Alembic revisions `0004_experiments` and `0005_posttrade` on startup.

## A reproducible demo

1. Open [Backtesting lab](http://127.0.0.1:8787/#backtest). The default fictional study uses RELIANCE, INFY and HDFCBANK. Compare the two selected strategy families using 10 training days and 5 test days.
2. Observe the timeline change when training is set to 15 days. Restore 10 and click **Run backtest**. This saves the normalized bars, costs and configuration under the active source account.
3. [Experiments](http://127.0.0.1:8787/#experiments) shows progress, results and recent runs. Expand a window to compare training scores and the chosen rule. Review daily results, fees, fills and any inventory left at closing time.
4. Select **Reconcile**. This reconstructs each stock's signed cash movement from its test executions and checks the fees, marked holdings and totals independently of the order matcher.
5. Choose **Rerun frozen data** to run the same input again and compare fingerprints. **Edit as new** uses the currently available data when submitted. It can differ from the prior frozen snapshot. Export JSON for a local review of the report, including fills. Raw candles and API credentials stay out of this export.

The default 30-session fixture gives four sequential test windows. Days 1–10 select a rule for days 11–15, days 6–15 select for days 16–20, and so on. The example is intentionally small and synthetic. Its results do not establish a trading edge. **Sample.html** contains a read-only example and never ingests private experiment records.

## Data and methodology

- The scanner option reuses completed sessions from [Market replay](REPLAY.md). Start the service with `--source public`, `--source kite` or `--source monetry` and let the scanner finish. Only use feeds you are allowed to retain. Each feed has its own experiment history. A scanner run needs at least one complete training and test window across all selected symbols. If history is short, reduce the windows and review their coverage. No missing observations are interpolated.
- Choose one to six stocks. Each common weekday must have all 75 ordered five-minute bars in IST. Only dates shared by all selected stocks are eligible. Gaps between dates can occur. The source may omit a stock or contain revisions. Trailing days that cannot complete a test window are excluded.
- Strategies use a common target quantity. Day hold enters after the first bar. Opening range uses the first 3, 6 or 12 bars, enters after a close above their high and exits on a close below the range midpoint. Moving averages compare fast and slow pairs of 3/9, 5/15 and 8/21 bars. Each rule may enter once per day. Per stock, the largest training P&L after costs wins. Ties follow the listed order, restricted to selected families.
- Each test window starts after its training period. Windows advance by the test length. Test dates do not overlap. Later training windows may reuse earlier test dates. Changing future prices must not change an earlier decision. Repeatedly tuning against the same test results can still overfit.
- Each stock gets a separate fixed daily budget. Every day starts flat with that budget. Cumulative P&L is additive, without compounding, overnight carry or transfers. If losses accumulate, the research curve is not a promise that the next day's budget could be financed. Maximum drawdown uses the initial aggregate capital and daily closes.
- Orders execute at eligible future opens using [replay fill rules](REPLAY.md). Slippage is already in the price. Fees are charged per fill. The time exit is scheduled to allow the final five opens to execute. Unfilled positions are marked at the last close and flagged as residual shares. Costs are configurable assumptions, not a broker tariff or tax calculation.
- The benchmark applies day hold to the same stocks with the same size, constraints and costs. It is an intraday comparator. The test does not use an index or assume unlimited liquidity. A trade counts a filled entry. One entry or exit may have multiple fills.

## API and recovery

All endpoints are on loopback under `/api/v1/experiments`. Commands need JSON, the catalog's `X-Edge-CSRF` token and an `Idempotency-Key` unique to a logical command. Retrying an identical request with that key returns its original run ID. Reusing the key for a different operation returns a conflict. Money in the API is integer paise.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | base | Source coverage, worker status, defaults and 50 most recent runs |
| POST | base | Freeze the data and queue a run. Returns HTTP 202 with an ID |
| GET | /{id} | Settings, status, checkpoints, report and fingerprints |
| POST | /{id}/cancel | Revoke a queued or running job |
| POST | /{id}/retry | Resume a failed or cancelled run from its checkpoint |
| POST | /{id}/rerun | Queue a distinct child run from the original frozen inputs |
| GET | /{id}/audit | Rebuild completed strategy cash flows and compare report totals |

Example request body

```json
{
  "name": "Opening range vs moving averages",
  "source": "demo",
  "symbols": ["RELIANCE", "INFY", "HDFCBANK"],
  "models": ["breakout", "trend"],
  "train": 10, "test": 5, "quantity": 10
}
```

Control requests use an empty JSON object. Input snapshots are deduplicated by account and digest. Workers claim a lease and run calculations outside the SQL transaction. Each finished window is a checkpoint. A cancelled or expired lease cannot publish a stale result. Incomplete work can be recalculated on recovery. Failed attempts back off before a manual retry is needed. Closing the dashboard tab leaves the worker running while the server is active.

The audit compares strategy executions and closing values with the report. It does not independently validate market data quality or benchmark execution. Experiment orders never enter Paper Desk, the separate [settlement book](SETTLEMENT.md), external alerts or a broker. Local reports can contain sensitive research. Exclude them from public commits.

## Verify

```sh
python -B -m unittest tests.python.test_walkforward tests.python.test_study_audit
python -m pip install -r requirements-test.txt
python -B -m unittest tests.python.test_experiment_jobs
```

The suite includes duplicate submissions, interrupted work, recovery from a checkpoint, stale publication, cancelled jobs, source isolation and price changes beyond an evaluated period.
