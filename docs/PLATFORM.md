# Team Desk · Workspaces and API access

Phase 3F.5 and 3F.6 add multiple organizations and paper accounts to a single local Edge Desk server. The default installation uses SQLite. PostgreSQL, Redis and Docker are optional. A demo run uses simulated data and requires no market login. The personal dashboard and offline sample display fictional, read-only previews.

## Try it with two books

Stop any running copy and back up your team data before migrating. On Windows, run **TeamDesk.cmd**. On other platforms, install Python 3.11 or later and run these commands from the project folder in a virtual environment.

```sh
python -m pip install -r requirements.txt
python paper_api.py --team --source demo --setup
```

1. Create the first home administrator privately at the terminal if prompted. Sign in at [Team Desk](http://127.0.0.1:8787/#workspaces). An existing team book remains at `/` as `home/main`, with its previous members and financial records.
2. As home administrator, create the organization `quant`, label it **Quant research** and choose its initial administrator. This provisions `quant/main`. Add a second account called `momentum` under `quant`. Each account gets an independent administrator. IDs start with a lowercase letter and allow up to 24 lowercase letters, digits or underscores.
3. Choose **Open** on `quant/main`. Sign in with that account's credentials. From **Access**, add local team members, including a second reviewer if you want to test [maker-checker approvals](ACCESS.md). Reusing a username in two accounts creates two independent memberships.
4. Place a simulated order. Switch to `quant/momentum` using Workspaces and sign in. Compare order history and balances, then switch back. In the same browser you can keep a different session in each account. Use separate browser profiles for two people in the same account.
5. From home, suspend the first account. The server stops accepting requests for it, disconnects its sockets, drains admitted work and stops its workers. Its URL returns 404. Resume it and sign in again. The ledger survives. An organization suspension covers all its accounts and preserves individual suspensions. Home stays available.

Only a home administrator sees the full directory, provisions books and changes availability. Other members see only their current account and can enter another known address to sign in. There is no automatic membership, impersonation or data migration between accounts. A home administrator controls provisioning and has the credentials they chose at setup. Have each account administrator change the initial password at handover.

## Connect a Python client

In **API keys** within the intended account, choose a label, lifetime and minimum scopes. For this example choose **paper** in `quant/main`. The dashboard shows the new secret once, for up to 60 seconds. Put it in a private credential manager. The example prompts without echoing and uses only the Python standard library.

```python
from getpass import getpass
import json
from urllib.request import Request, urlopen

base = "http://127.0.0.1:8787/w/quant/main"
token = getpass("Edge Desk API key: ")
request = Request(base + "/api/v1/paper", headers={"Authorization": "Bearer " + token})
with urlopen(request, timeout=10) as response:
    book = json.load(response)
    print("Ledger revision", book["revision"])
    print("Requests left", response.headers["X-RateLimit-Remaining"])
```

For the home book use `http://127.0.0.1:8787`. Never paste credentials into a URL, repository, screenshot or chat. The server stores a digest and a display hint. Owners can rotate and revoke their keys. An account administrator can review metadata and revoke another member's key. The default lifetime is seven days, with a maximum of 30 days and ten active keys per owner. A rotation replaces the old token in one transaction. If you miss the reveal, rotate again.

| Read scope | Example GET | Typical client |
| --- | --- | --- |
| market | `/api/state` | Scanner display |
| paper | `/api/v1/paper/reconcile` | Ledger check |
| risk | `/api/v1/risk` | Portfolio monitor |
| research | `/api/v1/experiments` | Notebook |
| operations | `/api/v1/ops/metrics` | Monitoring collector |

Each call requires an active key, a current enabled owner and permission from both scope and role. Keys cannot submit orders, approve, modify limits, manage credentials, administer users or open WebSockets. An invalid Authorization header takes precedence over a valid browser cookie on protected routes. Password changes, role changes and user disabling revoke outstanding credentials. Logging out closes a browser session. Suspending a book makes its keys unusable while suspended. Unexpired, unrevoked keys can work again after resume.

## Request limits and job budgets

**Usage & limits** shows the current account's consumption. An account administrator can update limits with a reason and a confirmation. Changes are versioned, audited and preserve current usage. Administrators and auditors can review the latest changes.

| Default | Unit | What counts |
| --- | --- | --- |
| 600 | Requests per minute per credential | Each key separately, or all browser sessions for a member combined |
| 3,000 | Requests per minute per account | All authorized business HTTP calls combined, including dashboard polling |
| 100 | New jobs or saves per IST day | New risk submissions, experiments and saved replays |
| 8 | Active jobs per account | Queued, running and retrying risk jobs and experiments combined |

Both minute windows are fixed and reset at the next minute boundary. A request consumes both budgets or neither. A failed business operation can consume request capacity. Login has its own failed-attempt controls. Public assets, health checks, management endpoints and WebSocket frames are outside these business request budgets so an administrator can recover access. These limits do not cap total disk space or CPU time.

Job admission happens inside the SQL transaction that saves the job. A failed transaction rolls back the charge. Duplicate receipts and previously saved replays avoid a second daily charge. A failed or cancelled accepted job still counts. Retrying that same job checks capacity again. A new experiment run is a new charge. The day resets at midnight in India.

| HTTP signal | Client action |
| --- | --- |
| 401 | Check account URL, expiry and credential |
| 403 | Check scope, current role and browser-only restrictions |
| 404 for a workspace | Check the address and suspension state with the home administrator |
| 409 | Refresh current state before submitting a revised command |
| 429 | Read `scope` and wait the `Retry-After` seconds before retrying |
| 503 | Check storage availability before retrying the same command |

Metered responses include `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` (Unix seconds). Browser writes use the current account's anti-forgery token. Limit changes also require an idempotency key, version, limits and reason.

## Storage and operations

- Use one server process on one trusted computer, listening on loopback. All accounts share the operating system, application process, browser origin, database service identity and configured market source. Keep the machine and browser profile private. This is a local paper simulator. Public hosting, hostile tenants and live execution are outside its design.
- The home directory maps validated organization and account IDs to randomly generated storage slots. SQLite uses the original `local/team-<workspace>.sqlite3` and adjacent `local/accounts/<slot>.sqlite3` files. PostgreSQL uses the existing team schema plus an `edge_book_<slot>` schema per additional book. Setup requires schema creation privileges. The server does not accept arbitrary schema or file names from clients.
- Each book has separate identity and approval tables, sessions, keys, ledger, saved portfolios, experiments, replay archives, queues, usage, audit data, telemetry and stream namespace. Shared market input is used by the research tools. The [daily close supervisor](DAILY_CLOSE.md) checks active books without a browser visit. Interactive workers, including risk, experiment and outbox workers, start on first access after launch or resume. Open each book with other pending work after a restart. Keep the number of active books appropriate for the host.
- Stop the server before backing up or restoring the entire SQLite data directory. For PostgreSQL, keep the directory and account schemas in the same consistent database backup. Startup applies migrations through 0014. Additional active books migrate during the first close scan or interactive opening. Missing account storage fails closed. A failed provisioning attempt may leave unreferenced storage. Inspect it against a verified backup before any manual cleanup.
- The directory at `/api/v1/workspaces`, key administration at `/api/v1/keys` and usage at `/api/v1/usage` require a browser session. Add the current book's URL prefix for account requests. Only home exposes directory writes. Changing a URL never grants membership.

## Verify locally

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_workspaces tests.python.test_api_keys tests.python.test_quotas tests.python.test_team
node tests/js/test_platform.cjs
```

The test suite creates temporary accounts. The PostgreSQL CI job uses a disposable database. It exercises separate schemas, credential rotation, concurrent admission and transaction rollback. The browser tests in `tests/js/test_platform.cjs` use a simulated DOM and require no account credentials.

Design references include the OWASP [multi-tenant security](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html) and [authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) cheat sheets.
