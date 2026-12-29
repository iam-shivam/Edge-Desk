# Real-time surveillance and anomaly detection

Open **PaperDesk.cmd** with the demo source. Choose [Trade surveillance](http://127.0.0.1:8787/#surveillance) for the review queue and [Anomaly lab](http://127.0.0.1:8787/#anomalies) for the detector, thresholds and full replay. The [offline example](../Sample.html#anomalies) contains an independent fictional account. It uses the same Python model and cannot change a policy.

The default installation runs Python and SQLite locally. The service also supports PostgreSQL. Redis and Docker remain optional. Training and scoring require no network, credentials, external AI service or extra Python packages. Back up your paper database before first startup. Migration 0019 adds a checkpoint, policy history and request receipts. Existing cases and decisions remain intact. The first scan rebuilds its checkpoint from the journal and can surface historical anomalies.

## Try it

1. Open Anomaly lab. On a new account, the first eight manual submissions populate the account profile. The ninth and subsequent submissions receive scores. Open the offline example to explore a populated account immediately.
2. Select a scored order. The upper chart displays the latest 100 scores and today's cutoff. Decision details retain the threshold at the time. Accepted and rejected manual orders count. Machine-generated children and synthetic exchange flow are excluded from model inputs.
3. Change **Test cutoff**. Compare false positives, missed examples and recall. This control only changes the validation preview. It has no effect on the worker.
4. Inspect **Order transitions**. A link counts consecutive accepted manual submissions between instrument-side nodes among the last 32 manual submissions. The reverse count shows how often the sequence ran the other way. The model counts same-instrument side changes over at most 60 seconds. These are account activity patterns. The graph has no counterparty or identity data.
5. In Trade surveillance, choose an unusual activity case to see its source revision and feature sensitivity. Open a review, add a note, then dismiss or escalate using the [case workflow](IMPACT_SURVEILLANCE.md). Closing or dismissing cases does not train or change the detector.
6. In Anomaly lab, use **Verify full replay** when the event backlog is zero. Compare every saved case and the model checkpoint with a fresh reconstruction. A mismatch calls for investigation. This action never repairs a ledger, changes a decision or resubmits an order.

## Processing guarantees

- The paper transaction marks its local notification only after a successful commit. A dedicated surveillance thread also checks the SQL revision every second for missed notifications or another process's writes. The experiment worker runs independently. Both threads share one Python process and its CPU.
- The first scan verifies the entire journal. Further scans fetch only new revisions and postings, resume from the saved paper snapshot and verify receipts, balances, orders and ledger entries using the same settlement replay logic. SQL scopes each consumer by account. PostgreSQL uses a repeatable-read snapshot. Locks are released before running calculations.
- The consumer persists its rolling windows and profile together with the verified revision, paper snapshot and case inserts. A competing consumer rechecks the old checkpoint digest under the account lock. A losing worker discards its calculation. Stable case IDs and request receipts prevent duplicate cases or policy decisions on retry.
- A bad checkpoint or unreconciled batch stops advancement. The dashboard reports the last verified revision. Corrections to already processed history require a full audit to detect. Keep independent backups. The checkpoint checksum detects accidental changes and does not protect against someone able to rewrite the database and checksum together.
- The worker stores one full OMS snapshot per account. Snapshot validation, serialization and ledger checks still scale with account size. Only detector windows and the number of events replayed on the normal path are reduced. The last-batch rate and P95 processing time cover local computation and database work for up to 100 nonempty batches, excluding time waiting in the queue. Restarting resets those timing samples.
- A receive-only WebSocket sends an opaque change marker, then the dashboard fetches the current authorized view. Clients reconnect and periodically refresh if notifications are lost. The socket checks session, account, origin and role again on updates and heartbeats.

## Detector and limits

The versioned **paper-iforest-1** model uses 48 randomly partitioned trees. Each tree samples 64 of 320 generated routine sequences without replacement. The split stops at depth six, a singleton, or identical observations. A terminal node uses the expected unsuccessful-search path correction. The anomaly score is 100 times two raised to the negative mean corrected path length divided by the corresponding expected length for 64 observations. Shorter paths imply higher isolation. The default review cutoff is 64.

The five inputs are size relative to the median of up to 32 prior manual submissions, recent submission count, rejection count, accepted same-instrument side reversals and number of instruments. The last four use the current submission and up to 32 prior submissions within 60 seconds. Volume-based execution surveillance continues to use actual reconstructed fills, including eligible child executions.

A separate rule flags a manual order of at least 10 shares reaching six times the prior median submission size after warm-up. This complements the model's limited sensitivity to isolated size spikes. Rule priorities are separate from model scores. One case per symbol and rule is normally recorded per 60 seconds, while each blocked self-cross is retained. Each model hit retains an explanation comparing the actual score with the score after replacing one feature at a time by its training median. These are local sensitivities, not causal effects. A high score cannot establish wrongdoing.

The model uses synthetic training sequences with seed 23156. A separate seed range generates 120 routine examples and 30 examples each of bursts, reversals, repeated rejections and size spikes. The threshold slider recomputes the confusion matrix on those 240 validation examples. A further 150 generated sequences compare the model alone with the model plus the size rule. All examples share simulation assumptions. Measured precision and recall apply only to those exercises and should not be used to predict real-world fraud accuracy.

Drift uses a smoothed population stability index on the latest 32–100 scores relative to routine validation scores. Bins split at 40, 45, 50, 55, 60 and 65 with one added count per bin. A value at or above 0.25 prompts inspection. It never triggers enforcement or silent retraining.

## Policy and API

The active policy holds a model cutoff of 45–85, 3–20 rejected submissions per minute, 1–30 seconds for rapid withdrawals and a 2–15× executed-volume threshold. A proposal requires a note and current policy version. A decision requires the pending version and its own note. In team mode a different administrator or risk manager must approve or reject it. Personal mode allows the owner to perform both steps. An approved policy takes effect at the next committed paper revision. Replay applies the policy in force at each revision, keeping the prior rolling history.

| Endpoint | Purpose |
| --- | --- |
| GET `/api/v1/paper/surveillance` | Scoped queue, evidence and rule descriptions |
| GET `/api/v1/paper/surveillance/model` | Worker, profile, benchmark, thresholds and recent decisions |
| GET `/api/v1/paper/surveillance/audit` | Independent full replay and case comparison |
| POST `/api/v1/paper/surveillance/policy` | Propose, approve or reject a versioned policy |
| POST `/api/v1/paper/surveillance/review` | Existing note and disposition workflow |
| WS `/ws/v1/surveillance` | Change marker and heartbeat only |

In team mode reads require admin, risk or auditor access. Writes require admin or risk access. Browser POSTs use the existing JSON, CSRF and Idempotency-Key requirements. API key permissions are unchanged.

## Reproducible demo

From the repository root, in the existing Python environment, run

```sh
python -B -m edgedesk.diagnostics.check_surveillance
python -B -m unittest tests.python.test_anomaly tests.python.test_monitor tests.python.test_intelligence_api tests.python.test_team
node tests/js/test_anomaly.cjs
```

The drill creates a temporary SQLite account, checkpoints 40 baseline decisions, adds a burst of 12 rejected orders, then verifies that the consumer processed only the 12 new revisions and obtained the same cases as full replay. The timings are one local exercise and vary with machine load.
