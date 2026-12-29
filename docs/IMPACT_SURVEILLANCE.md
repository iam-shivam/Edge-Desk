# Market impact and trade surveillance

The [real-time surveillance extension](REALTIME_SURVEILLANCE.md) adds checkpointed replay, an independent listener, an order-size rule and a local Isolation Forest. The original rules below show the default thresholds. Anomaly lab shows active settings.

Run **PaperDesk.cmd** with the demo source. The default local SQLite setup works without Docker, Redis, a broker login or an external market feed. Team Desk supports the same workflow with role checks. If you already use PostgreSQL, keep the existing configuration. Back up the paper database before the first startup. Alembic migration 0018 adds four tables and keeps existing exchange events intact.

Alternatively, from a Python environment at the repository root run

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

## Try it in five minutes

1. Open [Liquidity lab](http://127.0.0.1:8787/#liquidity). Select INFY and compare bid and ask sizes at each venue. The two central levels are the best bid and ask. The 2 bp totals count shares close to the composite midpoint. Imbalance is 100 × (bid shares − ask shares) / total shares. Missing two-sided spreads appear as a dash.
2. Keep the initial 60 shares and 6 intervals. Run **Compare schedules** with thin depth. Compare fill percentage alongside P95 cost. A cheap partial fill can leave a large remainder. Switch between schedules on the first path to inspect cumulative fills and the next refresh's price shift.
3. Download **CSV** for the aggregate results or **JSON** for parameters, frozen quotes, model version, aggregate results and the first path per schedule. The selector lists the latest 30 experiments per symbol. Each submission observes a new snapshot. To reproduce the exact study, use the exported source and configuration with the same model and Python version.
4. In [Smart routing](http://127.0.0.1:8787/#routing), select **Liquidity aware** and preview a small order. Check the executable percentage, price levels and estimated cost. Only submitting a paper order changes the account. **Venue replay** can reconstruct the recorded depth response.
5. Open [Trade surveillance](http://127.0.0.1:8787/#surveillance). New accounts normally have an empty queue. For a read-only demonstration, open [the offline example](../Sample.html#surveillance) in a browser. For a local exercise in a disposable demo account, submit five orders exceeding the paper order value limit for one symbol within one minute. Each rejection is recorded. Wait for the verified revision to catch up. Review the evidence and leave a note. Choose a disposition and export the case.

To reproduce a downloaded experiment without starting the server, run this Python snippet from the repository root after renaming the download to `run.json`.

```python
import json
from pathlib import Path
from edgedesk.trading.impact_lab import simulate

run = json.loads(Path("run.json").read_text(encoding="utf8"))
assert simulate(run["source"], run["config"]) == run["result"]
```

## Model assumptions

These are fictional stress scenarios for testing software. No coefficients have been fitted to an exchange. The lab models displayed depth and simultaneous executable allocations. It does not simulate time in transit, rejections after dispatch, queue races or tax settlement. The live paper router continues to enforce the existing risk, reservation and acknowledgement rules. Schedules submitted on Algo execution still use the single exchange.

- An actual routed fill removes its shares immediately. At the next active venue refresh, signed net fills across refreshing venues feed a slow component with 92% retention. Local net flow feeds faster pressure with 65% retention. Signed pressure is capped at 400 shares per component. The slow midpoint adjustment in paise is the signed integer square root of four times absolute slow pressure. The affected side also widens using the square root of local directional pressure. Prices round outward to venue ticks.
- Each side withholds a decaying number of shares, starting at the best price. Withholding is capped at 60. Truncation toward zero ensures the effect disappears. Inactive venues freeze. Time is counted in simulated refreshes. A manual mark event resets the model. New journal deltas include the state for replay. Legacy events keep their original hashes.
- The liquidity-aware policy adds a scarcity penalty to fee-adjusted price. In paise per share it is the smaller of 80 and the integer part of 10 × (requested shares + twice the withheld shares on the executable side) / max(1, top-three-level shares). Existing eligibility, limits and price priority within each venue still apply. The preview shift assumes a fresh market. It is never charged as a fee.
- Each seeded Monte Carlo path shares the same exogenous moves and size changes across immediate, TWAP, VWAP, POV and adaptive schedules. A fresh copy of the initial displayed book is shocked at every interval. Only the experiment's own pressure accumulates. VWAP uses a synthetic U-shaped profile. POV uses cumulative simulated volume. Adaptive sizing considers currently executable depth. Unfilled immediate shares are left unfilled.
- Normal increments have 0.45 bp standard deviation. Volatile uses 4 bp. Normal displayed size is 80–120% of the frozen book. Thin depth uses 25–45%. Wide spreads add 6 bp per side. A crash adds a 150 bp downward move halfway through and thins subsequent depth. Outage excludes venue A. Originally ineligible venues remain excluded.
- Cost is side-adjusted implementation shortfall against the initial midpoint in basis points of requested notional. It includes venue fees and marks missed shares at the final unaffected reference. P50, P95 and P99 use nearest ranks. With few paths, tail percentiles may equal the maximum. Paid cost and paired impact average only paths with comparable fills. Impact measures how much earlier pressure changed the cost of buying or selling the same quantities at those venues. It is already reflected in shortfall. A zero-fill trial still contributes to shortfall and the zero-fill count.

## Review policy

Each scan reads a consistent snapshot, replays the account, and verifies receipts and postings before advancing its checkpoint. The worker skips unchanged revisions. A verified revision behind the current revision means the queue may be incomplete. An audit failure leaves the last verified checkpoint in place. The detector groups partial executions by symbol and account revision. External-only prints are excluded. Signals describe account activity. They cannot establish a person's identity, intent or fraud.

| Signal | Priority | Evidence |
| --- | ---: | --- |
| Possible spoofing | 95 | An unfilled near-touch quote at least three times the displayed same-side best size is cancelled within 10 seconds of placement following an opposite manual fill. |
| Blocked self-cross | 90 | The matcher rejects an attempted cross against an own resting order. |
| Possible layering | 85 | Three overlapping near-touch orders at distinct prices on one side were manually withdrawn within 10 seconds each. |
| Rapid round trips | 80 | Six alternating manual executions within 60 seconds, zero net quantity, price range within 10 bp. |
| Execution size spike | 75 | At least 10 shares and 4× the median of the previous 5–20 active revisions for the symbol. |
| Rapid cancellations | 65 | At least four unfilled manual withdrawals within 10 seconds each, covering at least 80% of eligible placements in 60 seconds. |
| Repeated rejections | 55 | Five rejected manual submissions in 60 seconds. |

Near-touch means within 10 bp of the same-side best external price at placement. Only manual resting limits count toward cancellation patterns. Replacement withdrawals, IOC remainders, risk cancellations and child orders are excluded. Repeated signals for the same rule and symbol are suppressed for 60 seconds except blocked self-crosses. A stable rule version, symbol scope through the event revision, and account key prevent duplicate cases on replay. Reviewers should check the account history and market context before deciding whether to escalate.

A case starts open. Move it into review, then dismiss or escalate it. Close an escalated case when follow-up is complete. Each change appends a timestamp, authenticated reviewer, decision and required note. The original evidence stays unchanged. Concurrent changes require the current case version. Exported JSON includes notes, so handle it as private account data.

## Service contract

Paths below use the `/api/v1/paper` prefix. Session requests use the existing workspace URL. POST requires JSON, `X-Edge-CSRF` and a unique `Idempotency-Key`. Reuse the key and same body when a response is lost.

| Method and path | Scope in team mode | Function |
| --- | --- | --- |
| GET /routing?symbol=INFY | Book | Frame, per-venue metrics, composite depth and CSRF token |
| POST /routing/preview | Book | Check a limit ticket with optional LIQUIDITY priority |
| GET /liquidity?symbol=INFY | Book | Recent runs and latest detail. Supply `run` for a saved ID |
| POST /liquidity | Admin, risk, trader | Queue an isolated study. Returns HTTP 202 and an ID |
| GET /surveillance | Admin, risk, auditor | Counts and 25 cases. Optional `status` and `offset` |
| POST /surveillance/review | Admin, risk | Apply `case_id`, `version`, `status` and `note` |

Book roles include admin, risk, trader and auditor. The heatmap shares the existing `/ws/v1/routing` feed. No new API key scopes were granted. Each account permits four queued or running jobs, 10–250 paths per run and 2–12 intervals. SQL leases expire after 120 seconds, with up to three claims and fencing against late results. A calculation exception marks a run failed. Restarting the service recovers queued and expired work. The surveillance worker runs independently of these experiments and resumes from its last verified checkpoint.

## Verification

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest tests.python.test_intelligence tests.python.test_intelligence_api tests.python.test_routing tests.python.test_team
node tests/js/test_intelligence.cjs
```
