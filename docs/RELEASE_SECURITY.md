# Release security and deployment approvals

Phase 3K.5 builds release evidence. Phase 3K.6 enforces two signing roles on an enrolled local paper stage. Try [Release security](../Sample.html#governance) without installing anything. The sample contains fictional data. Select a request, inspect its fingerprints and search the inventory. **Open report** reads a `governance.json` snapshot locally. A snapshot cannot authorize a switch.

## Try the complete signing rehearsal

Use a reviewed Git checkout containing the [canary baseline](CANARY.md), a clean committed application, Python 3.11 and an activated virtual environment. Install the optional tooling below. Use pip 23 or newer for the [version 1 report](https://pip.pypa.io/en/stable/reference/installation-report/). Run the commands from the repository root. Each build and evidence directory must be fresh. This example uses PowerShell.

```powershell
python -m pip install -r requirements-test.txt -r requirements-governance.txt
New-Item -Type Directory -Force local
python -B deploy/release.py build --output local/edge.zip | Set-Content -Encoding ascii local/release.json
python -B deploy/canary.py --bundle local/edge.zip --receipt local/release.json
python -m pip install --dry-run --ignore-installed --only-binary=:all: --report local/runtime-plan.json -r requirements.txt
python -B deploy/govern.py rehearse --bundle local/edge.zip --receipt local/release.json --canary local/canary.json --plan local/runtime-plan.json --output local/security
python -B deploy/govern.py verify --bundle local/edge.zip --policy local/security/test-policy.json --evidence local/security --decision local/security/test.approval.json
```

On Bash, create the directory with `mkdir -p local` and use `> local/release.json` for the receipt. Stop on any error. The canary must report `PROMOTE` for this exact ZIP. Build and compare only code you trust. The comparison runs application code on the host. The rehearsal generates two disposable keys in memory, checks both signatures, validates the SBOM schema and tests altered metadata and archive bytes. It never changes an installed release. Import `local/security/governance.json` to see the result.

| Evidence | What to review |
| --- | --- |
| `release.cdx.json` | [CycloneDX 1.6](https://cyclonedx.org/docs/1.6/json/) inventory of archive files and resolved runtime wheels with SHA-256 digests. It excludes build tools, Python itself and OS packages. |
| `runtime.lock` | Exact direct and transitive versions, extras and one approved wheel hash per distribution. Generate a fresh plan for each OS, architecture and Python target. |
| `audit-summary.json` | Coverage and advisory IDs from [pip-audit](https://github.com/pypa/pip-audit). The default policy requires coverage of every dependency and zero reported findings. |
| `request.sig.json` | An [Ed25519](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/) signature binds the ZIP digest, revision, canary, audit, lock, SBOM, target, policy, intended action, current slot and 24-hour validity window. |
| `test-policy.json` and `test.approval.json` | Public keys and detached sample review. Anyone can generate a rehearsal. Use an independently trusted policy for real verification. |

The package job in GitHub Actions runs this rehearsal, checks the schema and retains `paper-supply-chain` evidence for 14 days. The existing release gate requires the package job to succeed. Rehearsal keys never grant access to your enrolled stage. A Linux CI wheel lock generally differs from one built for Windows.

## Enroll a separate local stage

The default is `local/governed-stage`. Keep it separate from `local/stage` and from personal trading records. Existing stages retain their original controls. Docker, AWS and broker credentials are unnecessary. For a different empty directory, pass the same `--root PATH` to every stateful command. Use the managed dashboard for a custom root after activation.

Generate the signing keys in separate operator accounts or on separate trusted machines. Each operator runs only their own `keygen` command. Use private directories outside the checkout with owner-only permissions. The commands prompt for a passphrase of at least 12 characters and create encrypted PKCS#8 private keys with sibling `.pub` files. Compare the public fingerprints independently and send only the public files to the stage operator. The example assumes the public copies are in `local/`.

```powershell
python -B deploy/govern.py keygen --key "$HOME/edge-keys/builder.pem"
python -B deploy/govern.py keygen --key "$HOME/edge-keys/reviewer.pem"
python -B deploy/govern.py init --builder local/builder.pub --reviewer local/reviewer.pub
```

Keep separate custody of the private keys. The application enforces distinct keys, while human independence depends on custody. A single developer can practice both roles. The policy cannot be overwritten by `init`. Retain a trusted copy of `local/governed-stage/governance/policy.json` separately, protect the host, clock, checkout, review database and backups, and use a fresh enrolled root to rotate keys. Treat the staging filesystem as trusted. Administrators who can alter the manager or replace all state are outside this protection.

## Request, review and install

1. The builder uses the checked ZIP, receipt, report and plan from the first section. The builder signs the evidence and queues a local copy of the ZIP. Note the returned request ID.

```powershell
python -B deploy/govern.py request --key "$HOME/edge-keys/builder.pem" --bundle local/edge.zip --receipt local/release.json --canary local/canary.json --plan local/runtime-plan.json --output local/request-01
```

2. The reviewer inspects the signed payload, checks the target and evidence against a trusted policy, then signs an approval or rejection. Replace `REQUEST_ID` and the example policy path. The reviewer needs read access to the stage and evidence. Review comments are visible in exported reports. Keep secrets out of them.

```powershell
python -B deploy/govern.py inspect --id REQUEST_ID
python -B deploy/govern.py verify --bundle local/edge.zip --evidence local/request-01 --policy "$HOME/edge-keys/trusted-policy.json"
python -B deploy/govern.py review --id REQUEST_ID --choice approve --note "Verified candidate, paper ledger and package inventory" --key "$HOME/edge-keys/reviewer.pem" --out local/decision.approval.json
```

3. In the primary demo workspace of Paper Desk, open **Release security**, refresh, select the matching request and choose **Select signed decision**. Confirm the note and verdict, then record it. Only the signed JSON belongs in the browser. In team mode, administrators and risk users can record a decision and auditors can inspect it. The CLI equivalent is below.

```powershell
python -B deploy/govern.py record --decision local/decision.approval.json
python -B deploy/govern.py status
```

4. The release operator stops the managed service before applying. Recording consent alone leaves the running slot untouched. Use the approved lock to prepare a wheel cache or omit `--wheelhouse` for an online installation.

```powershell
python -m pip download --only-binary=:all: --require-hashes -r local/request-01/runtime.lock -d local/wheels
python -B deploy/govern.py apply --id REQUEST_ID --wheelhouse local/wheels
python -B deploy/release.py serve --root local/governed-stage
```

Open [the managed review queue](http://127.0.0.1:8788/#governance). The dashboard shows the latest 20 requests. The API accepts signed decisions only, with CSRF protection and an idempotency key. The release manager checks the action, current slot, digest, validity period, target platform and signatures before installation. It uses a new virtual environment and [hash-checked wheel installation](https://pip.pypa.io/en/stable/topics/secure-installs/). The API probe, financial checks, second authorization and file verification must pass before the atomic pointer change. The managed service rechecks the package, approval, dependency lock and application files at startup. Protect the installed virtual environment separately.

## Handling a blocked release

- A repeated identical verdict is safe. A conflicting verdict is refused. Rejected, expired or stale requests need a new request and review. Expiry prevents a new activation. An already active release can restart.
- For rollback, select the exact previous ZIP and its corresponding receipt, passing canary and matching installation plan. Submit a new request with `--action rollback` and a new output directory. Review, record and apply that ID. The manager checks the previous digest and schema and carries forward the latest demo book. Direct deployment, direct rollback and automatic canary promotion cannot switch an enrolled stage.
- The default audit checks public package names and versions online. An unavailable, partial or failing scan blocks signing. Keep the raw pip report local as index URLs may be sensitive. Audit coverage reflects the available advisory data at scan time. It cannot prove a dependency is safe.
- For a disconnected demonstration with a previously prepared plan, pass `--offline` to `rehearse`. For an unscanned demo stage, explicitly use `--offline` at **both** initialization and request time. The dashboard shows the exception. Signature checks and wheel hashes remain required. Use a populated wheel directory to install without network access.
- If setup fails, inspect `python -B deploy/release.py status --root local/governed-stage`. Keep the previous slot and book intact. On Windows use a short staging path if the host restricts long paths.
- The [optional AWS deployment](DEPLOYMENTS.md) uses its existing environment controls. Local signing policies cover only enrolled local demo stages. This feature provisions no cloud resources, remote signers or production approvals.
