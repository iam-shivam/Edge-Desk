# Shadow trading and canary release decisions

Phases 3K.3 and 3K.4 compare two real application revisions on reproducible paper orders. The simulator routes a growing share of a synthetic client’s requests to a candidate. The other worker processes the same request on its own database. Neither worker receives a personal account, a live price stream or a broker connection.

## Run it locally

1. Use a complete Git checkout on Python 3.11 with a clean committed application tree. Install `requirements-test.txt` in a virtual environment. The normal demo uses two local Python processes and SQLite. Docker and AWS are optional.
2. Run the following commands at the repository root.

```sh
python -m pip install -r requirements-test.txt
python -B deploy/canary.py
```

3. Open [Canary releases in Paper Desk](http://127.0.0.1:8787/#canary) and select **Refresh**. Alternatively, open [the offline dashboard](../Sample.html#canary) and load `local/canary.json`. The offline examples illustrate a clean run, one-paise difference, latency breach and missing worker. The source desk reads the last saved evidence. Check its timestamp and commit IDs before relying on it.
4. Select any completed stage to compare latency and its cumulative audit. Open **Release evidence** for the commit and SHA-256 of each archive. The page is read-only. An imported report stays in the browser and cannot switch a release.

The default baseline is commit `3762777e6f93972081942df553990e327b18827b` from Phase 3K.2. The candidate is the current committed HEAD. For a different reviewed baseline, pass `--baseline FULL_COMMIT_SHA`. Use `--output local/comparison-01.json` for a fresh file instead of replacing the default latest report. An extracted source archive supports the offline dashboard. To build the two releases, use a Git checkout containing both commits.

**Run only reviewed code.** Each worker runs extracted Python modules under the same virtual environment and OS user. The worker uses isolated Python imports, a short environment allowlist and a temporary SQLite directory. This separates application state, but provides no security sandbox for untrusted commits. No package installation or network feed is needed during comparison.

## What the canary actually routes

[The controller](../deploy/canary.py) creates two verified packages, rejects identical commit IDs and starts one [worker](../deploy/shadow_worker.py) per release. A fixed IST clock and identical idempotency keys make the simulation repeatable. The selected primary goes first. Its limit order ID drives the next cancel. The mirror gets the same command before the next step. A failed stage immediately prevents further candidate routing. The test never splits incoming dashboard orders or writes synthetic trades into the selected book.

| Stage | Candidate first | Baseline first | Requests compared |
| --- | ---: | ---: | ---: |
| Shadow | 0 | 20 | 20 |
| 10% | 2 | 18 | 20 |
| 50% | 10 | 10 | 20 |
| 100% | 20 | 0 | 20 |

Each stage runs two ten-command sequences on fictional INFY and RELIANCE prices. They include a partial market fill, a retry of its original key, a fill at a changed price, a partial exit, a reserved limit order and cancellation, an oversell rejection and a closing trade.

The controller compares per-command decisions, receipts, reserved and available balances, positions, orders, realized and unrealized profit, and journal entries. It compares content digests for large structures. After every stage the workers independently replay the stored events and verify settlement. They calculate charges using the existing intraday example rates. The estimates are reported separately from gross cash and P&L.

Independent checks require the expected replay flags, rejection, revision sequence, flat-book cash and realized P&L, fill counts, postings and fee reconciliation. A complete run on the current fixture reaches **72 distinct revisions, 32 fills and 81 postings** in each database. Each starts at ₹100,000 and ends at ₹99,976 gross cash, including a simulated ₹24 loss. The simulator records amounts in integer paise.

## Decision policy

| Decision | What triggers it | Result |
| --- | --- | --- |
| PROMOTE | Four stages pass, including audits and timing checks | Eligible for activation. Only explicit local promotion changes a slot. |
| ROLLBACK | Financial difference, failed candidate check or excessive latency | Candidate allocation returns to zero. Remaining waves stop. The original release remains selected. |
| HOLD | Missing worker evidence, a baseline invariant failure or a refused installation | Stop and investigate. Recheck the selected slot and health before retrying. |

The [policy](../edgedesk/operations/canary.py) computes nearest-rank P95 and P99 of each worker’s 20 store calls per stage. The limits are the larger of 250 ms or 3 times baseline P95, and the larger of 1,000 ms or 4 times baseline P99. These defaults are regression checks for a short local run. P99 here is the slowest sample. The measurements exclude package creation, startup, IPC and reconciliation. Use the [benchmark suite](PERFORMANCE.md) for sustained performance measurements.

Exit code 0 means the comparison passed, 1 means a blocked decision and 2 means the inputs or output failed verification. A preflight error may leave the prior report in place. The dashboard uses `GET /api/v1/ops/canary` with the existing monitoring permission. Missing evidence is empty, stale staging slot evidence is withheld, and malformed evidence produces HTTP 503. Reports are for inspection only. The manager always recomputes a decision before promotion.

## Optional automatic local promotion

For an [enrolled paper stage](RELEASE_SECURITY.md), run the comparison without `--promote`. A passing canary is one input to the signed request. The switch also requires a signed review and an explicit apply command.

Use a dedicated disposable demo staging directory. Follow the [release guide](DEPLOYMENTS.md) for storage, backups, recovery and startup. These commands assume a new staging root and a fresh package name. Replace the digest placeholder with the value from the reviewed first command.

```sh
python -B deploy/release.py build --revision 3762777e6f93972081942df553990e327b18827b --output local/baseline.zip
python -B deploy/release.py deploy --root local/canary-stage --bundle local/baseline.zip --sha256 APPROVED_SHA256 --expected empty
python -B deploy/release.py status --root local/canary-stage
```

Stop the selected paper service before promotion. Replace `CURRENT_SLOT` with the active slot from status. Use a trusted local path.

```sh
python -B deploy/canary.py --promote local/canary-stage --expected CURRENT_SLOT
python -B deploy/release.py status --root local/canary-stage
python -B deploy/release.py serve --root local/canary-stage
```

This mode uses the selected package as baseline. After a successful replay, the existing release manager checks both the slot ID and baseline digest under its writer lock. It verifies the exact candidate again, copies the latest managed book, and runs startup, recovery, schema and ledger checks before selecting the new slot. A successful switch preserves the previous release for [application rollback](DEPLOYMENTS.md). A staging root with isolated dependencies retains that setting. The comparison itself uses the controller’s environment. Rehearse dependency changes separately.

The staging report lives at `STAGING_ROOT/canary.json`. Check `status` after a crash, timeout or report write error. The atomic release pointer determines the selected version. The report is separate evidence. Existing staging deployments from before 3K.3 can be inspected by importing the report into the newer offline sample.

## CI and testing

The package job in [Offline checks](../.github/workflows/tests.yml) fetches history and compares the exact candidate ZIP and receipt with a fresh build. It blocks publication of `edge-release` on a failed comparison and retains `paper-canary` for 14 days when a report exists. CI uses the pinned reference, which may differ from the release installed on a staging host. AWS deployment remains a separate manual workflow. No production rollout or live funds are involved.

```sh
python -B -m unittest tests.python.test_canary tests.python.test_deployments
node tests/js/test_canary.cjs
```

For an interview demo, show a clean comparison, the first failed field in **₹0.01 drift**, and the stopped stages. Explain how a stale operator decision, a duplicated order and a ledger change are caught at different points.
