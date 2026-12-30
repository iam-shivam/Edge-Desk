# Paper staging and rollback

Phases 3K.1 and 3K.2 package the committed Edge Desk application, validate a release on an isolated book, then select it for the next start. Use a single, trusted staging host with a private directory. The default workflow runs on Python 3.11 and Git. Docker, AWS, Redis, a broker login and PostgreSQL are optional for local development.

## Five-minute walkthrough

Run these commands from a Git checkout with a clean application tree and a Python 3.11 virtual environment. An extracted source ZIP can show the sample dashboard. Building packages needs the Git history.

```sh
python -m pip install -r requirements-test.txt
python -B deploy/rehearse.py --output local/rehearsal.release.json
```

Open [Deployments](../Sample.html#deployments) and select **Open report**. The static dashboard initially shows a fictional example. A report stays in the browser. A normal source server shows **Local checkout**. A staged service shows **Managed staging** with a refresh button and status export. Ledger counts are measured at activation. **Release identity** contains the full digest and slot ID. **Rollback** compares the selected and previous schema revisions. Matching revisions permit a rehearsal, and the candidate must still pass all the checks.

The drill uses a temporary database. It deploys two labels on the same commit, refuses a wrong package digest, submits a simulated INFY order after the second deployment and rolls back. It retries the identical request and checks the original receipt, revision, cash and ledger. The report survives, the temporary deployment does not. Use a fresh filename on repeat runs. For a real compatibility test, stage two different commits in order.

## Run a persistent local instance

For a stage that requires two signatures, follow [Release security](RELEASE_SECURITY.md) before the first install. The direct commands below apply only to an unenrolled stage. The optional AWS sandbox has its own controls.

```sh
python -B deploy/release.py build --output local/edge.zip
python -B deploy/release.py deploy --bundle local/edge.zip --sha256 APPROVED_SHA256 --commit APPROVED_COMMIT --expected empty
python -B deploy/release.py serve
```

Replace the uppercase placeholders with the 64-character digest and 40-character commit from the reviewed build receipt. Only install trusted builds. A matching digest checks bytes and does not establish the producer's identity. Use the same Python environment for serving. Add `--isolated` to **deploy** to create a per-slot environment and install binary wheels for the dependencies in `requirements.txt`. This requires access to the package index, including on isolated rollback. CI reproduces the source archive. Transitive dependencies are resolved at installation.

Open [the staged dashboard](http://127.0.0.1:8788/#deployments). The service binds to loopback and uses a dedicated demo SQLite book. Keep this unauthenticated staging app private. The ordinary Paper Desk database and workspace configuration stay separate. To manage another staging directory, pass the same `--root PATH` to every operation except build. Never point this manager at a personal workspace or a shared drive.

### Promote a candidate or roll back

1. Read the current slot and save the status report from another terminal.
2. Stop the managed service with Ctrl+C. Confirm there are no other writers. Keep a separate backup before changing schemas. Expect a maintenance window.
3. For a new version, build into a fresh ZIP path from the approved commit. Repeat the deploy command with its digest, commit and the current slot in place of `empty`. For rollback, use the command below with the active slot.
4. Review `status`, restart the service and check the staged dashboard and [ledger reconciliation](http://127.0.0.1:8788/api/v1/paper/reconcile).

```sh
python -B deploy/release.py status --output local/before.release.json
python -B deploy/release.py rollback --expected CURRENT_SLOT
python -B deploy/release.py status
python -B deploy/release.py serve
```

An OS lock excludes concurrent switches and the managed server. A stale expected slot stops the operation. Installing the selected digest again is a no-op. The local CLI permits omitting `--expected` on deploy. Use it when multiple operators can intervene. Rollbacks always require the current slot.

### What survives a switch

- `local/stage/packages` contains digest-addressed archives. `slots` contains each extracted release, its private book and optional virtual environment. Protect this directory as account data and monitor free space. Failed candidates and old slots are retained for investigation. Retire them manually only after a backup and verification of both selected versions.
- Each switch copies the latest SQLite book through its backup API. The candidate runs migrations and an actual loopback FastAPI probe. The checks cover demo identity, asset availability, open recovery controls, settlement replay, ledger reconciliation, schema and the financial row digest. A failed candidate leaves the selected application and its database in place.
- `status.json` selects the serving slot and one rollback target through atomic file replacement. It retains the latest 30 attempts. The server verifies the installed sources and schema before starting. Never edit the pointer by hand. On an interrupted switch, inspect `status` and restart the verified selection. A missing pointer with existing slots requires operator recovery.
- Rollback checks the previous package against a fresh copy of the **current** book. Different schema revisions block rollback. Resolve a recovery hold through the [Reliability centre](RESILIENCE.md). For schema changes, review a forward repair or a separately validated recovery plan. Application rollback is distinct from [disaster recovery](RECOVERY.md).
- `GET /api/v1/ops/deployments` reports only approved status fields. It returns `managed=false` outside staging and fails closed on a mismatched slot. Team access requires monitoring permission. The dashboard has no endpoint to execute deployment commands or accept arbitrary server paths.

## CI and promotion

The [canary comparison](CANARY.md) runs the exact CI artifact against a pinned prior commit in isolated SQLite books. The package job requires a successful comparison and keeps the `paper-canary` report separately. A standard local `deploy` is still a direct operation. Use the canary command with `--promote` to make local activation conditional on a successful comparison against the selected release.

[Offline checks](../.github/workflows/tests.yml) builds a source-only ZIP from tracked runtime paths, reproduces it, rehearses that exact ZIP and runs Terraform formatting, validation, mocked plans and shell syntax checks. The `edge-release` artifact contains `edge.zip`, `release.json` and `staging.release.json` for 14 days. The last file describes a disposable test. The **Release quality gate** also requires the offline matrix, database integration and resilience jobs. Require this gate in branch protection.

[Paper staging](../.github/workflows/staging.yml) is a separate manual dispatch on `main`. It runs only when the repository variable `EDGE_AWS_ENABLED` equals `true`. For deploy, it accepts a successful push run of the exact CI workflow for the same main commit. It downloads that run's package, checks the receipt and uploads the ZIP under its digest. Status and rollback use the host's release state without uploading a package. The workflow serializes operations and waits for the Systems Manager command. Each successful dispatch uploads a status report for the dashboard. A timeout leaves the outcome unknown. Read the host status and check the command ID before retrying.

## Optional AWS sandbox

**Cost and data boundary.** Planning against a real account needs account access. Applying the plan creates billable resources. Use a disposable account, an existing private subnet with HTTPS egress, a budget and an existing GitHub OIDC provider. The region defaults to `ap-south-1`. The host needs access to Amazon Linux packages, SSM, S3 and PyPI. The Terraform configuration creates no VPC, NAT, SSH ingress, public web endpoint or broker credentials. Its single EC2 root disk is disposable. Replacing the host, including through bootstrap changes, can erase the staged book. Back up anything important independently before infrastructure changes.

### Validate without AWS

Use Terraform 1.13.5 and run the following from the repository root. Initialization downloads the locked provider. [Terraform mock providers](https://developer.hashicorp.com/terraform/language/tests/mocking) supply the AWS data for the tests. No AWS account or apply is required.

```sh
terraform -chdir=infra/aws fmt -check -recursive
terraform -chdir=infra/aws init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra/aws validate
terraform -chdir=infra/aws test
```

### Enable staging deliberately

1. Protect `main` and create a GitHub environment named `paper-staging`. Restrict deployments to `main`, require reviewer approval and prevent self-review where available. The role trust uses the exact environment subject and audience, so the environment's branch rule matters. Review [GitHub's AWS OIDC guide](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws). Leave the repository switch off until these controls are in place.
2. Inspect [the Terraform module](../infra/aws/main.tf). Configure protected state storage and locking for shared operation. Local state and saved plans are sensitive. Keep the working directory private. Use a separate infrastructure identity with permissions to manage the declared resources. The workflow has no Terraform apply step.
3. After reviewing costs and the selected account, replace the subnet placeholder, review the exact plan and run the apply command only if you want to create the resources.

```sh
terraform -chdir=infra/aws init
terraform -chdir=infra/aws plan -var="subnet_id=PRIVATE_SUBNET_ID" -out=staging.tfplan
terraform -chdir=infra/aws show staging.tfplan
terraform -chdir=infra/aws apply staging.tfplan
terraform -chdir=infra/aws output -json staging_variables
```

4. Copy the five outputs into environment variables in GitHub's `paper-staging` environment. Set `EDGE_AWS_REGION`, `EDGE_AWS_ROLE`, `EDGE_AWS_BUCKET`, `EDGE_AWS_INSTANCE` and `EDGE_AWS_DOCUMENT` as Actions configuration variables. Use short-lived OIDC credentials. Confirm the host has completed cloud-init, has a recent SSM agent with [environment variable interpolation](https://docs.aws.amazon.com/systems-manager/latest/userguide/documents-schemas-features.html) and appears as an online managed node.
5. Enable `EDGE_AWS_ENABLED=true` at the **repository** level. On `main`, run **Paper staging** with `status` first. Select `deploy` with a green CI run's numeric ID and the returned slot or `empty`. For `rollback`, provide the latest active slot. A successful operation returns the new selection. Open the downloaded report locally or use an independently authorized SSM port-forwarding session to the instance's localhost port 8788.

The publisher role can upload release ZIPs and send [Run Command](https://docs.aws.amazon.com/systems-manager/latest/userguide/run-command.html) through the dedicated document on the one host. It also has invocation-result access, which needs review in shared accounts. The root wrapper admits three operations. It checks the expected release before stopping systemd, runs the manager as `edgepaper` and restarts the selected service. After a failed start it attempts a compatible rollback if there was a different prior selection. Verify service readiness separately after failures. The status report describes selected releases and their validation, not continuous host uptime.

Set the repository switch to `false` to stop future workflow deployments. This leaves resources running. For teardown, archive any required evidence, retire the versioned release objects according to your retention policy and review a Terraform destroy plan using the same state and inputs. The bucket refuses forced deletion. Confirm the final resource inventory and charges independently.
