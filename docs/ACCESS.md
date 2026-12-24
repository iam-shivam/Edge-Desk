# Team access and financial approvals

Team Desk adds named accounts and two-person approvals to the Edge Desk paper dashboard. It runs on one trusted computer. Docker, Redis, a live market feed and a broker login are optional. No order or payment is sent to a broker or bank.

## Start a workspace

1. On Windows, run **TeamDesk.cmd**. It uses the same virtual environment as PaperDesk.cmd. The first run needs internet to install the pinned Python packages.
2. In the terminal, create the first administrator for the default **demo** workspace. Choose a lowercase username of 3–40 characters starting with a letter. Letters, digits, dots, underscores and hyphens are allowed. Enter a unique password of 12–128 characters twice. Input is hidden. There are no default credentials or public sign-ups.
3. Open [the local dashboard](http://127.0.0.1:8787/#access) and sign in. In **Access**, create a second account with the **Risk** role for the reviewer. Let each user change their password privately on first use. A password change signs out their sessions.
4. Use a separate browser profile or private window for the reviewer. Ordinary tabs share cookies. Keep the server terminal open and press Ctrl+C to stop it. Restarting requires everyone to sign in again.

For a terminal setup, use a Python virtual environment in the project directory.

```sh
python -m pip install -r requirements.txt
python paper_api.py --team --workspace training --setup
```

To provision the administrator without starting the server, run the first line below once. After provisioning, use the second line for normal starts. Keep the source and workspace the same on both commands.

```sh
python paper_api.py --team --workspace training --source demo --init-admin
python paper_api.py --team --workspace training --source demo
```

**PaperDesk.cmd** still opens personal mode without sign-in or approvals. It uses a separate book. **Sample.html** is an offline demonstration. It cannot administer users or post decisions. Personal bots, journal entries, saved personal trades and delivery settings are excluded from Team Desk. A data source selected by the host can still supply market data to signed-in users.

## Multiple paper accounts

The original workspace is `home/main`. From [Workspaces](http://127.0.0.1:8787/#workspaces), its administrators can add organizations and accounts, or suspend access. Each additional account has independent users, roles and sessions. Create its members from **Access** after signing in to that account. See [Workspaces and API access](PLATFORM.md) for storage, keys and limits.

## Who can do what

The server checks each request. The dashboard hides unavailable actions. Each member has one role per paper account. Members of the same account and source share its paper book.

| Role | Paper book | Financial approvals | Other access |
| --- | --- | --- | --- |
| Admin | Trade, cancel, enter quotes, halt and resume | Propose and review all five types | Account management, access history, risk operations, research |
| Risk | Read, halt and resume | Propose and review all five types | Risk operations, reconciliation, research |
| Trader | Trade, cancel, enter quotes and halt | Propose settlement only | Research and read team risk |
| Analyst | No access to the book or stream | No access | Market dashboard, derivatives, replay and experiments |
| Auditor | Read and reconcile | Inspect requests and outcomes | Access history and read research results |

All users can manage their own sessions and password. An administrator can disable another account, revoke sessions or change its role. Role changes and disabling revoke the affected sessions. Account administrators cannot change their own role or enabled state through this interface.

### Monitoring and recovery permissions

Admins, risk managers and auditors can view [financial events, delivery history and system health](OPERATIONS.md). Only admins and risk managers can request retries and replay. These actions are recorded with a reason and affect the audit index only. Analysts and traders have no access to these tabs or the corresponding API routes.

## Try a two-person review

1. As the maker, open the settlement page, enter a small **paper cash adjustment** with a reason and confirm the request. Only Admin or Risk can propose an adjustment.
2. Open **Approvals**. Check the amount and resulting cash. The request is pending and the book is unchanged. The maker can cancel the request and cannot approve or reject it.
3. As another authorized user, reload **Approvals**, select the request, inspect the financial effect and approve it. Rejection requires a reason. If the maker is disabled, a reviewer can still reject the request, but cannot approve it. Confirm the decision.
4. Compare the decision in **History** with the new settlement balance. A rejection or cancellation leaves the balance unchanged. Try a second request, change the book before approval, then refresh. A stale request cannot be applied. Cancel or reject it and propose a fresh calculation.

The protected operations are paper trading limits, settlement batches, settlement calendar changes, corporate actions and cash adjustments. The normal direct write endpoints for these operations are disabled in team mode. Paper orders, cancellation, manual demo quotes, emergency halts and resumption still follow their individual role rules. A trader can stop trading immediately. Only Risk or Admin can resume it.

The server previews the operation, records its inputs and binds it to the relevant book and settlement revisions. At decision time it checks the identities, permissions and financial state again. The approved effect and decision commit in one database transaction. A failed transaction leaves the request pending. Retries with the same idempotency key and identical inputs return the existing receipt. After a connection failure, reload the queue and history before making another request.

## Storage and trust boundary

- Workspace names start with a lowercase letter and contain up to 24 lowercase letters, digits or underscores. SQLite uses `local/team-default.sqlite3` by default or `local/team-<workspace>.sqlite3`. With the [PostgreSQL settings](PAPER_DESK.md), the database role needs permission to create and use the dedicated `edge_team_<workspace>` schema. Identities and paper accounts are also separated by source.
- Protect the project directory, database and backups with operating-system permissions. Stop the server before copying SQLite data and keep associated journal files together. For PostgreSQL use a consistent database backup. Never commit local databases or credentials. Keep a second trusted administrator for continuity. Initial setup cannot overwrite existing accounts.
- Run one server process on loopback. This is a local HTTP application. Do not expose it through port forwarding, public tunnels or a reverse proxy. Browsers share cookies across ports on the same hostname. Use one team server per browser profile and avoid running untrusted local services.
- The two-person check requires two distinct accounts. Independent people and separate credentials are an operational responsibility. An administrator can provision additional accounts. A machine or database owner can change stored data. The linked approval history helps detect inconsistent records but is not an externally anchored audit trail.
- Password hashes use Argon2id. Short-lived access tokens last 10 minutes. Refresh credentials rotate and expire at the end of an eight-hour session. Credentials use HttpOnly cookies. Restarting the server discards the signing key. Repeated login failures trigger a cooldown. Access history and approval history are separate.

## API and verification

The browser handles authentication automatically. Integrations should keep a private cookie jar, obtain the CSRF value from `GET /api/v1/auth/session`, and send it as `X-Edge-CSRF` on writes. Bind requests to the signed-in session with `X-Edge-Session`. Use a unique `Idempotency-Key` per financial operation and retain it for retries. Never log passwords, cookies, session headers or refresh credentials.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/v1/auth/login`, `/refresh`, `/logout` | Open, renew or end a session |
| `GET /api/v1/auth/sessions`, `POST /api/v1/auth/revoke` | Inspect sessions or revoke one |
| `GET /api/v1/approvals` | Inspect pending items and recent decisions |
| `POST /api/v1/approvals` | Submit a typed operation and its versioned inputs |
| `POST /api/v1/approvals/{id}/approve`, `/reject`, `/cancel` | Record the decision or withdraw the proposal |

Run the focused tests from the repository root using a test environment with the API dependencies and Node.js.

```sh
python -m pip install -r requirements-test.txt
python -m unittest -v tests.python.test_identity tests.python.test_team tests.python.test_approvals
node tests/js/test_access.cjs
```

See the [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) and [password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) for the underlying security practices.
