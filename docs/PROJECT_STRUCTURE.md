# Working on Edge Desk

Edge Desk runs from a checkout or extracted ZIP. Start commands at the root. The small root Python launchers delegate to the same package used by the tests. The package uses explicit imports and resolves the project directory from [paths.py](../edgedesk/paths.py), so launching from a shortcut with a different working directory keeps the same files.

## Entry points

| Task | Windows | Python |
| --- | --- | --- |
| Research with synthetic data | Open [Sample.html](../Sample.html) offline | `python -B terminal.py --source demo` |
| Personal paper dashboard | `PaperDesk.cmd` | `python -B paper_api.py --source demo` |
| Authenticated paper dashboard | `TeamDesk.cmd` | `python -B paper_api.py --team --source demo --setup` |
| Single scheduled audit pass with the web server stopped | See [Daily close](DAILY_CLOSE.md) | `python -B daily_worker.py --team --source demo` |
| Offline scanner smoke test | `python -B Check.py` | `python -B Check.py` |

Use Python 3.11 or later. Research can run with the standard library. For the paper dashboard install [requirements.txt](../requirements.txt) in a virtual environment. SQLite is the local default. [PostgreSQL and Redis](DOCKER.md) are optional. The root command files remain suitable for existing shortcuts and local schedules.

## Python package

| Path | Responsibility |
| --- | --- |
| [web](../edgedesk/web/) | HTTP servers, FastAPI application factory, dashboard rendering and asset allowlist |
| [accounts](../edgedesk/accounts/) | Sign-in, sessions, workspace routing, roles, scoped keys and usage limits |
| [market](../edgedesk/market/) | Market feed adapters, instrument definitions, scanner inputs and exchange history |
| [streaming](../edgedesk/streaming/) | Quote ingestion, event bus and live stream state |
| [integrations](../edgedesk/integrations/) | OpenAlgo quotes, messaging workers and bot responses |
| [analytics](../edgedesk/analytics/) | Market analysis, strategy research, pairs and portfolio studies |
| [derivatives](../edgedesk/derivatives/) | Pricing, sensitivities, chains and volatility modeling |
| [backtesting](../edgedesk/backtesting/) | Historical replay, walk-forward experiments, results and study validation |
| [risk](../edgedesk/risk/) | Risk calculation, versioned portfolios and worker jobs |
| [trading](../edgedesk/trading/) | Simulated orders, [matching engine](../edgedesk/trading/matching.py), [market depth](MARKET_DEPTH.md), [exchange journal](EXCHANGE_RECOVERY.md), [execution quality](EXECUTION_QUALITY.md), ledger and account storage |
| [settlement](../edgedesk/settlement/) | Settlement, approvals, daily audits, [trade matching](TRADE_RECONCILIATION.md), [charges](CHARGES.md), [corporate actions](ENTITLEMENTS.md), [portfolio NAV](PORTFOLIO_NAV.md) and reconciliation cases |
| [operations](../edgedesk/operations/) | Transactional outbox, monitoring, traces and delivery history |
| [diagnostics](../edgedesk/diagnostics/) | Offline checks, recovery drills and optional comparisons |

For example, the [application factory](../edgedesk/web/paper_api.py) mounts the [case routes](../edgedesk/settlement/case_api.py). Each request checks the [account policy](../edgedesk/accounts/team_access.py) before the [case store](../edgedesk/settlement/case_store.py) checks roles, book revisions and the current case state. The [dashboard controller](../frontend/js/close.js) uses those routes. [Case tests](../tests/python/test_cases.py) cover stale reviews, concurrency and rollback.

## Browser and storage

- [Templates](../frontend/templates/), [scripts](../frontend/js/) and [styles](../frontend/css/) are separate. URLs such as `/app.js` and `/style.css` are unchanged. The [asset list](../edgedesk/web/assets.py) controls both HTTP servers and snapshot generation. For a new browser asset update that list and [index.html](../frontend/templates/index.html), then regenerate the demo with `python -B terminal.py --source demo --snapshot`.
- [Example statements and market data](../examples/) are templates. Keep a personal `journal.csv` in the project root. Local settings and databases stay in `local/`, optional binaries in `tools/` and the Windows Python environment in `.venv/`. These directories are excluded from Git. No data move is required for this refactor.
- The application uses [alembic.ini](../alembic.ini) and [migrations/](../migrations/) for both database engines. Back up existing books before upgrading schema versions. Package moves alone require no new revision.

## Verification

Run these commands from the root. The optional test dependencies enable FastAPI and SQL coverage.

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest discover -s tests/python -t . -v
python -B -m unittest tests.python.test_cases tests.python.test_close_integration
node tests/js/test_close.cjs
```

The [CI workflow](../.github/workflows/tests.yml) runs JavaScript checks, offline Python tests, database integration and container smoke checks. Use disposable test databases for the integration jobs. Keep test fixtures independent of local account data. When adding a new runtime directory check [Dockerfile](../Dockerfile) and [.dockerignore](../.dockerignore) for inclusion.
