# Edge Desk | Indian market research

A personal Python dashboard for comparing Indian equities, monitoring index options and simulating trades. The research service is read-only. The optional FastAPI backend accepts simulated orders only. No code path places broker orders.

## Financial history and integrity

Open [Financial history](http://127.0.0.1:8787/#accounting) in `PaperDesk.cmd` or try the [offline comparison](Sample.html#accounting). Compare an original paper close with later corrections, trace the recorded and effective dates, and investigate failed ledger and settlement checks. The [walkthrough](docs/ACCOUNTING.md) shows why a ₹2 correction can change trade cash while leaving delivered cash unchanged.

## Unified trade lifecycle

Run `PaperDesk.cmd` and open [Trade lifecycle](http://127.0.0.1:8787/#lifecycle) or explore the [recorded example](Sample.html#lifecycle). Trace simulated FIX orders through fills, corrections, clearing and partial delivery. Compare filled risk with settled balances and reproduce an interrupted acknowledgement without duplicating a posting. [Walkthrough, recovery and API](docs/LIFECYCLE.md).

## Portfolio margin and automatic paper liquidation

In [Margin Centre](http://127.0.0.1:8787/#margin), **Portfolio risk** compares classic charges with synthetic correlated losses and collateral limits. **Liquidation** previews or automates staged paper reductions after a deadline. Both modes start off. Replay earlier decisions in **Activity**. [Run the two-step demo](docs/LIQUIDATION.md) or open the [offline examples](Sample.html#margin).

## Paper margin and collateral

[Explore the offline example](Sample.html#margin) or start `PaperDesk.cmd` and open [Margin Centre](http://127.0.0.1:8787/#margin). Reserve and fill 350 INFY at ₹100, change the fictional mark to ₹80 and inspect the margin call. Pledge 50 GILT units to recover. The simulation keeps separate capital, can copy a FIX position snapshot, and never sends broker orders. [Walkthrough, formulas, team approvals and API](docs/MARGIN.md).

## Paper clearing and netting

[Try the offline example](Sample.html#clearing) or start `PaperDesk.cmd` in demo mode. On [FIX gateway](http://127.0.0.1:8787/#fix), log on and send the default INFY buy. Open [Clearing & netting](http://127.0.0.1:8787/#clearing) to review the ₹4,000 payable and 40 shares receivable. Lock the batch, deliver half, simulate a failure and retry. The journal keeps the original settlement when later corrections or reversals arrive. [Walkthrough, ledger rules and API](docs/CLEARING.md).

## Paper FIX 4.4 gateway

**Try a correction and a trade bust.** Open [FIX gateway](Sample.html#fix) for a six-step, read-only walkthrough. For interactive use, run `PaperDesk.cmd` in demo mode and open [the local dashboard](http://127.0.0.1:8787/#fix). In **Trade lifecycle**, correct the ten-share INFY fill to ₹99.95. Preview the ₹0.50 credit, confirm it, then bust the corrected execution. The [trade lifecycle guide](docs/FIX_GATEWAY.md#trade-corrections-and-trade-busts) includes the exact balances, independent read-only drop copy, WebSocket replay and simulated risk alerts. The paper gateway never connects to an exchange.

Double-click `TestFIX.cmd` or run `python -B -m edgedesk.trading.fix_gateway demo --quiet` with Python 3.11+. A local TCP client places a fictional 100-share order, receives fills of 40 and 10, then cancels the remaining 50. The test requires only Python.

Start `PaperDesk.cmd` and open [FIX gateway](http://127.0.0.1:8787/#fix). Choose **Log on** and **Send paper buy**. Restart the app and verify the same 40 shares and working order. Choose **Send simulated flow** and **Cancel** to reach two matched fills, 50 shares and zero reserved cash. Each trader's simulation is saved separately from the main paper account.

Select **Simulate connection failure** for an independent TCP exercise. A temporary SQLite broker disconnects after committing a fill. The client reconnects, retrieves the missing report and checks that the replay leaves the ledger unchanged. With the Paper Desk dependencies installed, use `python -B -m edgedesk.trading.fix_gateway recover` for the same test. The [protocol guide](docs/FIX_GATEWAY.md) and [offline walkthrough](Sample.html#fix) cover the controls and limits. Paper trading only. Docker and AWS are optional.

## Signed releases and deployment approvals

Open [Release security](Sample.html#governance) to review a sample request, search the package inventory and inspect the approval history. The [release security guide](docs/RELEASE_SECURITY.md) walks through generating a CycloneDX SBOM, auditing Python wheels, signing the exact release and recording an independent approval. Try the disposable rehearsal first. Enroll a separate local paper stage to enforce approvals for installs and rollbacks. Docker and AWS remain optional.

## Shadow trading and canary releases

Open [Canary releases](Sample.html#canary) and try **₹0.01 drift**. The dashboard shows where the first difference occurred and which stages stopped. In a Git checkout with the paper dependencies installed, run `python -B deploy/canary.py` to compare this commit with the verified 3K.2 baseline. Refresh **Canary releases** on Paper Desk or open `local/canary.json` in the sample. The [canary guide](docs/CANARY.md) explains the 80 paired requests, financial checks, timing limits and optional local promotion. No broker, AWS account or Docker installation is required.

## Paper releases and rollback

Open [Deployments](Sample.html#deployments) to compare releases, filter failed attempts and inspect rollback eligibility. In a Git checkout with `requirements-test.txt` installed, run `python -B deploy/rehearse.py --output local/rehearsal.release.json` and choose **Open report**. The rehearsal uses a disposable SQLite account and verifies a rollback after a paper trade. The [deployment guide](docs/DEPLOYMENTS.md) covers the local service, GitHub Actions, protected AWS staging and Terraform tests. Docker and AWS are optional.

## Reliability centre

Open [Reliability centre](Sample.html#resilience) to inspect a fictional missing fill and compare recovery evidence. The [recovery controls and release checks](docs/RESILIENCE.md) guide covers account holds, independent review and eight isolated failure scenarios. With the test dependencies installed, run `python -B -m edgedesk.diagnostics.resilience --output local/resilience.json` and choose **Open test report**. Docker is optional.

## Monitoring and recovery

Open [System health](Sample.html#health) to preview trace export, backup age and worker health. The [native monitoring guide](docs/MONITORING.md) covers OpenTelemetry, Prometheus, Grafana and metrics-only Team Desk keys. To rehearse a restart with fictional orders, run `python -B -m edgedesk.operations.recovery drill` in the paper environment. See [backup, verification and recovery](docs/RECOVERY.md) before upgrading an existing SQLite or PostgreSQL book. Docker remains optional.

## Load testing and database performance

Open **System health → Load benchmarks** in [the offline dashboard](Sample.html#health) or [Paper Desk](http://127.0.0.1:8787/#health). Compare concurrent FastAPI requests and database plans using the [SQLite](examples/benchmark.example.json) or [PostgreSQL](examples/benchmark.postgresql.json) report. To measure your machine, install `requirements-test.txt` and run `python -B -m edgedesk.diagnostics.benchmark --output local/benchmark.json` from the project root. Each stage uses a disposable paper account. The default runs without Docker. See the [workloads, results and migration notes](docs/PERFORMANCE.md).

## Liquidity and surveillance

Open [Anomaly lab](http://127.0.0.1:8787/#anomalies) to see the live surveillance backlog, Isolation Forest scores, order transitions and synthetic validation. Compare a candidate cutoff, review threshold changes and verify incremental detection against a full replay. See the [architecture and local recovery drill](docs/REALTIME_SURVEILLANCE.md) or try [the read-only demo](Sample.html#anomalies). Paper signals require human review.

Start **PaperDesk.cmd** in demo mode. [Liquidity lab](http://127.0.0.1:8787/#liquidity) streams venue depth and compares five execution schedules on seeded market paths. [Trade surveillance](http://127.0.0.1:8787/#surveillance) flags paper activity for human review. Inspect evidence, record a decision and export the case. SQLite is the default. Docker is optional. See the [model assumptions and API](docs/IMPACT_SURVEILLANCE.md) or [offline sample](Sample.html#liquidity).

## Simulated exchange and market depth

Open **PaperDesk.cmd** and choose [Market depth](http://127.0.0.1:8787/#depth). Place a paper limit order, watch its queue on the two-sided ladder and inspect each fill in the ledger and settlement report. The simulator shares the existing demo account and uses fictional liquidity. The WebSocket stream, matching engine and SQLite storage run locally without Docker or a broker login. See the [walkthrough, API and matching rules](docs/MARKET_DEPTH.md).

## Multi-exchange simulation and smart routing

Open [Smart routing](http://127.0.0.1:8787/#routing) to compare three fictional venues and preview a split by cost, speed or a balance of cost and execution risk. Submit a paper limit order, simulate an outage or lost acknowledgement and replay each venue against settlement. The router shares the existing paper account and uses the same SQLite or PostgreSQL setup. [Try the offline sample](Sample.html#routing) or [read the routing guide](docs/SMART_ROUTING.md).

## Exchange recovery and execution quality

After updating, back up existing paper accounts before startup. Migration 0017 adds a journal for each symbol. Use [Exchange recovery](docs/EXCHANGE_RECOVERY.md) to inspect a historical queue, verify fills against settlement and simulate a lost acknowledgement in a temporary SQLite account. [Execution quality](docs/EXECUTION_QUALITY.md) shows fill VWAP, side-adjusted slippage, estimated fees, missed-share cost and implementation shortfall. Both views are available from Market depth and in the read-only sample.

## Algorithmic execution and benchmarking

Use [Algo execution](http://127.0.0.1:8787/#algorithms) to schedule a paper parent order, pause or resume it and inspect child fills. [Execution benchmarks](http://127.0.0.1:8787/#execution-benchmark) compares immediate execution, TWAP, VWAP, POV, iceberg clips and adaptive sizing under identical simulated market inputs. Inspect the target curve, fee breakdown and parent shortfall or export CSV. SQLite runs locally with **PaperDesk.cmd**. Docker is optional. See the [walkthrough and API](docs/ALGORITHMIC_EXECUTION.md) or [offline comparison](Sample.html#execution-benchmark).

## Project structure

Run commands from the repository root. Start **TeamDesk.cmd** for the signed-in paper dashboard, **PaperDesk.cmd** for personal paper trading, or **Start.cmd** for research. For an offline preview open [Sample.html](Sample.html). The default paper setup uses SQLite. Docker is optional.

| Directory | Contents |
| --- | --- |
| [edgedesk/](edgedesk/) | Python application organized by business domain |
| [frontend/](frontend/) | Dashboard templates, JavaScript and CSS |
| [migrations/](migrations/) | Existing Alembic schema history |
| [tests/](tests/) | Python integration tests and JavaScript checks |
| [examples/](examples/) | Synthetic CSV templates |
| [docs/](docs/) | Setup, architecture, workflows and recovery guides |

See the [developer guide](docs/PROJECT_STRUCTURE.md) for the package map, test commands and storage locations.

## Corporate actions and portfolio NAV

Back up existing paper databases before the first launch. Migration 0016 adds action terms, review history, payment receipts and valuation snapshots. **PaperDesk.cmd** starts the personal dashboard and **TeamDesk.cmd** enables independent approval. Both run locally on SQLite. Docker is optional.

- [Corporate actions](http://127.0.0.1:8787/#corporate-actions) reconstructs delivered shares on the record date, previews dividends, bonuses and forward splits, and schedules approved paper credits. See the [entitlement guide](docs/ENTITLEMENTS.md) and [example CSV](examples/actions.example.csv).
- [Portfolio NAV](http://127.0.0.1:8787/#nav) reconciles cash, outstanding deliveries, dividend rights and marked holdings. Preview prices, save a dated valuation and inspect returns, drawdown and each symbol's contribution. See [portfolio accounting](docs/PORTFOLIO_NAV.md).
- [Run the end-to-end demo](docs/ASSET_SERVICING.md) to investigate a short payment and replay worker failures. The [offline sample](Sample.html#corporate-actions) includes fictional examples for both pages.

## Trade reconciliation and charges

Open [Trades & charges](http://127.0.0.1:8787/#trades) in Paper Desk or Team Desk. Select an IST date, check the brokerage and tax schedule, then export a paper CSV or preview a normalized external tradebook. Confirm to record the comparison. Team Desk routes discrepancies to the reconciliation inbox for independent review.

The [walkthrough](docs/TRADE_RECONCILIATION.md) covers matching, background recovery and the API. The [charge guide](docs/CHARGES.md) explains the editable NSE cash equity estimates. These estimates never post to cash or holdings. Back up existing data before migration 0015. SQLite is sufficient.

## Automated daily close and reconciliation cases

Open **TeamDesk.cmd** for both workflows. The default is local SQLite and simulated trades. Docker is optional.

- [Daily close](http://127.0.0.1:8787/#daily-close) schedules a per-account audit from 16:00 IST. Enable it with a reason in each participating book. The server discovers eligible books without a browser visit, recovers interrupted audits and flags missed days. PaperDesk.cmd also supports this feature.
- [Reconciliation inbox](http://127.0.0.1:8787/#cases) compares a settled statement, assigns discrepancies and requires a fresh comparison plus independent review before resolution. Financial corrections still go through Approvals. Use the [Financial audit](http://127.0.0.1:8787/#audit) page for a one-time comparison.
- [Walkthrough and recovery tests](docs/DAILY_CLOSE.md) cover the headless worker, the two-person workflow, role permissions and upgrade steps. Back up existing data before migration.

## Workspaces, API keys and usage limits

Start **TeamDesk.cmd** on Windows or run `python paper_api.py --team --source demo --setup` after installing the Python dependencies. SQLite works locally without Docker. Your existing team book stays at the home address.

- [Workspaces](http://127.0.0.1:8787/#workspaces) lets a home administrator create an organization and separate paper accounts. Each account has its own members, ledger, approvals, jobs and sign-in.
- [API keys](http://127.0.0.1:8787/#keys) issues expiring, read-only credentials for scripts. Rotate or revoke a key without changing a browser password.
- [Usage & limits](http://127.0.0.1:8787/#usage) shows request counts, daily saves and active job slots. An account administrator can change limits with an audited reason.

See the [account isolation walkthrough](docs/PLATFORM.md) for a two-account demo, Python example, defaults, recovery and tests. Personal mode and the offline sample show fictional examples of these pages.

## Financial events and observability

Start **PaperDesk.cmd** or **TeamDesk.cmd**. The [Event monitor](http://127.0.0.1:8787/#events) links a paper posting to its approval and delivery history. In the [Recovery centre](http://127.0.0.1:8787/#recovery) you can retry failed deliveries and verify a completed event without placing another order. [System health](http://127.0.0.1:8787/#health) shows request latency, traces, queue depth and alerts.

The financial queue and audit index use the same SQLite or PostgreSQL database as the paper book. Docker and Redis remain optional. Stop the server and back up any existing database before upgrading. The first startup imports prior journal history. [Run the recovery drill](docs/OPERATIONS.md) to see a worker stop between committing an audit entry and acknowledging delivery.

## Team sign-in and financial approvals

Run **TeamDesk.cmd** for a separate paper workspace with named accounts. On first launch, create the administrator privately in the terminal. Open [Access](http://127.0.0.1:8787/#access) to add another reviewer. Use [Approvals](http://127.0.0.1:8787/#approvals) to review paper limits, settlement batches, calendar changes, corporate actions and cash adjustments. A second authorized account must approve each change before it takes effect.

[Team setup, role matrix and a two-person demo](docs/ACCESS.md) cover SQLite, optional PostgreSQL and the local security boundary. Docker stays optional. Personal mode and the offline example do not require credentials.

## Walk-forward research and post-trade operations

Run **PaperDesk.cmd** on Windows. The local FastAPI dashboard uses Python and SQLite by default. Docker, Redis and PostgreSQL are optional. Back up an existing database with the service stopped before upgrading. The first startup adds the experiment tables and simulated settlement history.

| Dashboard | What to try |
| --- | --- |
| [Backtesting lab](http://127.0.0.1:8787/#backtest) | Train on 10 common sessions, test the next five and repeat across three fictional stocks. |
| [Experiments](http://127.0.0.1:8787/#experiments) | Inspect each held-out window, audit fill cash flows, rerun frozen inputs and compare fingerprints. |
| [Settlement](http://127.0.0.1:8787/#settlement) | Review a filled Paper Desk order, preview a working date and confirm delivery in a separate simulated book. |
| [Financial audit](http://127.0.0.1:8787/#audit) | Reconcile a local statement, explain differences, record a snapshot and export history. |

Read the [experiment guide](docs/STUDIES.md) and [settlement guide](docs/SETTLEMENT.md) for methods, local APIs, optional daily audits and limits. **Sample.html** contains read-only fictional examples. The two books stay separate. An experiment can never create a paper order, a settlement obligation or a broker trade.

## Market replay · historical sessions and execution stress

Start **PaperDesk.cmd** and open [Market replay](http://127.0.0.1:8787/#replay). Use the fictional sessions, a private [five-minute CSV](examples/replay.example.csv), or available historical sessions from the public, Kite or Monetry scanner. Step through candles, queue simulated orders, compare strategies and test price gaps, illiquidity and delayed fills. Save and reopen an isolated run without altering your Paper Desk account.

**Sample.html** includes a scripted offline timeline. See [data sources, execution assumptions and archive API](docs/REPLAY.md) to use your own data. The default Python and SQLite setup needs no Docker, Redis or broker session.

## Portfolio risk · versions and background jobs

Start **PaperDesk.cmd** and open [Portfolio risk](http://127.0.0.1:8787/#risk). Save a simulated equity portfolio, snapshot filled Paper Desk holdings or transfer positions from the Derivatives lab payoff builder. Reprice scenarios, inspect position contributions and net Greeks, and compare portfolio versions. Equity reports include historical VaR, expected shortfall and drawdown when all 253 closes are available.

The worker keeps its jobs in SQLite by default. PostgreSQL is supported. Docker and Redis are optional. **Jobs** displays work in progress, retries, lease recoveries and failed jobs. See [risk methodology, local API and crash recovery demo](docs/RISK.md). **Sample.html** offers an offline preview with fictional equity and options reports.

## Derivatives lab · options and volatility

Start **PaperDesk.cmd** and open [Derivatives lab](http://127.0.0.1:8787/#derivatives). Explore a fictional NIFTY or BANKNIFTY chain, select a premium to inspect five Greeks, click through an IV surface and build a strategy with up to six legs. Compare rolling volatility, EWMA and GARCH forecasts for the six stocks in Quant lab. No Docker, Redis or broker session is needed for the demo.

Use [the sample CSV](examples/chain.example.csv) to try multi-expiry imports. The Monetry adapter provides a single expiry when connected. The calculator and import require the local FastAPI server. **Sample.html** supports interactive exploration offline. See [setup, API, assumptions and limitations](docs/DERIVATIVES.md).

## Live stream · WebSockets and reconciliation

Start **PaperDesk.cmd** and open [Live stream](http://127.0.0.1:8787/#stream). The six-stock demo needs neither a broker session nor a Redis server. The tab shows quote freshness, reconnects, paper decisions and ledger replay. Compare a normalized cash and positions CSV locally. Paper execution stays independent of the streaming tape.

See [streaming setup and data sources](docs/STREAMING.md) for the optional Redis Streams worker, the direct Kite Connect and Monetry feeds, delayed public snapshots, and the optional Compose overlay. The saved HTML files contain a fictional, read-only stream.

## Paper Desk · FastAPI and portfolio risk

Open **PaperDesk.cmd** on Windows and visit [the paper dashboard](http://127.0.0.1:8787/). Start with ₹1,00,000 in a fictional account, enter a market, limit or stop order, change the simulated price and available volume, then inspect the double-entry ledger and reconcile the account. Orders and limits persist locally. The first launch in a fresh folder downloads Python dependencies.

Start with SQLite. PostgreSQL works directly or through [optional Docker Compose](docs/DOCKER.md). See [setup, API and simulation rules](docs/PAPER_DESK.md). **Sample.html** is a read-only example. **Paper trades** remains the separate historical record of the signal scanner.

## Start in two minutes

1. Clone the repository or extract the ZIP into a private, trusted folder. Use Python 3.11 or newer on PATH. The original research service uses only the standard library. Git is needed for the optional Monetry installation.
2. Open **Sample.html** for a fictional demonstration with option chains. Run **Export.cmd** to generate **Snapshot.html** locally with public market data and bot examples. Both reports are frozen. **index.html** is a server template.
3. Double-click **Start.cmd**. Open [the dashboard](http://127.0.0.1:8765/) and wait for the first scan. Alternatively, run `python -B terminal.py --source public`. Do not run multiple workers against the same data directory.
4. Open **Connections** to see each worker's last attempt and result. Ctrl+C stops a manual session. **Export.cmd** creates a fresh public Snapshot.html, excluding the journal, delivery log, paper ledger and account-specific options.
5. Use **Configure.cmd** to select your source and turn on private notifications. Read [the setup guide](docs/automation.md) for the exact fields. Option 3 registers an optional Windows sign-in task. Option 4 removes the task.

## New research tools

- Open **Quant lab** to screen 15 stock pairs, replay statistical arbitrage trades, compare three portfolio allocations and explore Monte Carlo risk in rupees. [Study design and controls](docs/QUANT_LAB.md) explains the training dates, evaluation periods, costs and limitations.
- Select **Algo comparison** for trend, momentum, and mean-reversion simulations on matching dates. Switch the stock and choose 252 or 756 sessions. Inspect returns, closing drawdown, higher trading costs, individual simulated trades and the nine moving-average combinations.
- **Market radar** and **Price structure** include a five-minute VWAP estimate and an external GoCharting shortcut. **NSE research** also links to the selected stock. Confirm the destination ticker before interpreting a chart.
- For optional read-only OpenAlgo quotes, run **OpenAlgo.cmd** after starting a trusted local OpenAlgo installation. It opens a separate public-data worker on port 8766. No broker or package is required for the standard comparison.
- See [Integration decisions and test instructions](docs/INTEGRATIONS.md) for the eleven reviewed projects, EPAT topics, Backtrader verification and data limitations.

## Telegram and WhatsApp without a broker

Open **Private bots** to preview Hinglish questions and check channel status. Alternatively, run **BotPreview.cmd** for a local chat simulation. These previews have no delivery capability. Configure a private Telegram bot or Twilio WhatsApp sender via **Configure.cmd** → 1 → Public, then start the worker and send **/help**. To get private scheduled reports, opt in during setup and send **/subscribe** in each chat. See [bot setup and commands](docs/automation.md). The **/calls** screen is an end-of-day observation using NSE history, separate from broker-based intraday signals. No broker login is required.

## Ask NSE in English or Hinglish

Open **NSE research** for RELIANCE and the latest retrieved movers. For another symbol, run **Start.cmd** and visit [Edge Desk](http://127.0.0.1:8765/). The research feature works in public, Kite and Monetry modes without a Claude account, broker connection or NSE API key. Demo mode stays offline.

Try either of these questions, or enter the exact uppercase ticker in the symbol field and choose a range.

- 5 saal ka data dekh kar RELIANCE ka trend, volume aur split/bonus history dikhao
- Aaj kin stocks mein sabse bada move ho raha hai aur kyun?

The local parser handles one ticker at a time or a movers question. It links matching recent filings where available. A price move alone cannot identify the cause. The form sends just the ticker and requested months to GET /api/nse. The backend queries these [official NSE MCP servers](https://www.nseindia.in/nse-mcp) using a fixed set of read-only operations.

| Source | URL | Use |
| --- | --- | --- |
| nse-bhavcopy | https://mcp.nseindia.in/bhavcopy/cm/mcp | Daily OHLCV and corporate actions across 1, 3, 6, 12, 36 or 60 months |
| cm-market | https://mcp.nseindia.in/cmmkt/mcp | Up to 10 gainers and 10 losers from the delayed All Securities lists, filtered for EQ |

The history client follows NSE's pagination cursor in chunks of at most three months. Successful results are cached for up to one hour within the same IST date in local/nse.sqlite3. Shorter queries can reuse cached rows. A different symbol or period may require several seconds. Missing price records are never forward-filled. Only regular EQ rows are shown. Other settlement series are excluded and their missing EQ dates are flagged. The page displays the last 50 raw closes' average when available and compares the most recent volume with up to 20 earlier sessions.

NSE's historical prices are unadjusted. Splits, bonus issues and demergers can distort comparisons. This tab is separate from the adjusted daily strategy test, paper trading and notification workers. Delayed movers refresh about every five minutes in regular hours. Check exchange timestamps, especially after the close or on holidays. Use only for personal, noncommercial information under NSE's terms. Keep real snapshots private. Use Sample.html for a fictional portfolio demonstration.

## Connect both brokers

- **Zerodha**. Use [the official Kite CLI](https://github.com/zerodha/kite-cli/blob/main/docs/INSTALL.md) and sign in through **KiteLogin.cmd** or `kite auth login`. The helper prefers an existing installation on PATH. Otherwise it attempts to fetch a checksum-verified Windows x64 release under tools. If Windows blocks the executable, keep security controls enabled and use an authorized installation. A detected binary alone does not establish access. Validate with `kite --json market quote NSE:INFY` in your own private terminal. [Kite CLI reference](https://github.com/zerodha/kite-cli/blob/main/docs/CLI_REFERENCE.md).
- **Angel One**. Launch **Monetry.cmd** to start [Monetry Terminal](https://github.com/phadmahadev-ops/monetery-terminal) on [port 8810](http://127.0.0.1:8810/terminal.html). The first standalone run clones the pinned project and installs dependencies in its own virtual environment. Connect Angel One in Monetry's live-price settings. Keep that service local. Manage its credentials and session in that project. Its independent Swing Lab requires its separate history setup. Edge Desk's lab downloads its own daily history.
- **Combined mode**. In Configure.cmd, choose 1, then 3 for Kite. You may also opt in to starting the pinned, already-installed Monetry server alongside the worker. Start with alerts off. Check that the scanner and quote workers return valid times, the Angel status reports live and the options page fills. The first option request can take a minute. The radar shows the latest available timestamp among broker and index feeds. Kite candles alone drive outbound alerts and paper entries.
- **Messaging**. The optional --notify flag controls legacy five-minute Kite alerts. The separate --bots and --updates flags control private NSE messages. Use [the setup guide](docs/automation.md). Never paste credentials into chat.
- **Unattended operation** needs an awake Windows PC, internet, signed-in user and valid broker sessions. The optional sign-in task starts the worker. It cannot renew login or bypass 2FA. Restart after changing settings. If starting Monetry independently, open it before Edge Desk. An unavailable broker remains unavailable without synthetic substitution.

## What runs

| Job | Normal session | Data |
| --- | --- | --- |
| Scanner | Startup and approximately 12 seconds after each five-minute boundary | Six NSE names in [research.py](edgedesk/market/research.py), nearly one month of closed bars |
| Equity tape | Public every 5 min, Monetry every 60 s, Kite quote batches every 20 s plus processing | NSE F&O underlying stocks with last price, change and source when supplied |
| Secondary broker | SSE subscription with reconnect | Monetry Angel ticks from /api/rt/stream |
| Options | About every 90 s | NIFTY and BANKNIFTY nearest-expiry near-ATM window |
| Global context | About every 15 min | GIFT Nifty, DXY, USDINR, oil, gold, global indices and US VIX |
| Filings and policy | About every 15 min | NSE disclosures and financial filings, RBI and Federal Reserve releases |
| Daily lab | At startup and periodically | Adjusted daily OHLC, about five years when available |
| Summary | After each scan | Watchlist breadth, leaders, breakouts, volume and historical outcomes |

Public quotes use NSE and unofficial Yahoo Finance endpoints and can be delayed, throttled or missing. [Monetry's chart endpoint](https://github.com/phadmahadev-ops/monetery-terminal/blob/main/sm/feed.py) uses Yahoo even when Angel One supplies the live overlay. [NSE session times](https://www.nseindia.com/market-data/market-timings) are interpreted as regular weekdays 09:15–15:30 IST. The scheduler slows outside those hours. It does not maintain a holiday or special session calendar. Check the individual timestamps.

## Signal definitions and limits

A close beyond 12 prior same-day bars is a break. Qualification needs efficiency at least 0.40 and volume at least 1.5 times the median of at least five previous sessions at that clock time. Efficiency is absolute net price movement divided by the sum of absolute bar-to-bar moves. An hourly range of 0.8% of price separates high and low volatility. Intraday results include overlapping observations. The default cost assumption is 10 basis points round trip. Change it with `--cost 15`. Missing bars can invalidate a full session. No quotes or alerts are invented.

Structure events use price-based definitions for breaks of structure, changes of character, fair-value gaps and sweeps. They cannot establish who traded. Options PCR and max pain cover only the displayed strikes. Exchange option timestamps are unavailable. IV is displayed as reported. Public headlines link to the publisher and do not cover every macro event. The correlation panel uses aligned stock returns. Global quotes provide context, without implying causal relationships.

Daily research trains on 252 sessions and tests the selected candidate on the next 63. It compares breakout, pullback and mean-reversion candidates with cash eligibility and a buy-and-hold benchmark. Results cover a selected watchlist and simplified costs. Paper trading is a forward simulation at the next bar's open through the sixth bar's close. The simulated entry can precede real-world detection latency. Up to ₹10,000 per symbol, no same-symbol overlap, no overnight entry and no fill at missing prices. Voided trades are omitted from realized P&L. Review the separate paper audit before assessing results.

Each eligible Kite signal must arrive within five minutes of its close before 15:30. A unique channel, symbol and bar key is claimed in SQLite before each attempt. Pending or unconfirmed events need manual reconciliation. Delivery acceptance is not handset confirmation. The last paper-eligible signal is 15:00. Messages may continue later but never place orders.

## Private inputs and analysis

Copy examples/journal.example.csv to journal.csv and replace examples with your own closed trades. Use IST entry time and net rupees after costs. Each scan groups results by setup, hour and mistake tag. To add optional language-model summaries, first run a locally installed Ollama model, then use `python -B terminal.py --source public --model MODEL_NAME`. Only the deterministic market summary goes to [the local generate endpoint](https://docs.ollama.com/api/generate). Avoid cloud-routed models if you need strictly local processing. The model cannot generate alerts.

## Developer notes

- GET / serves the UI. GET /api/state supplies the current JSON document. GET /api/health exposes attempted jobs and durations. Only loopback hosts and explicit routes are accepted. The personal dashboard has no sign-in. For authenticated paper workspaces use TeamDesk.cmd. Do not forward this port or bind it publicly.
- The local SQLite database contains observations, paper trades, transitions and delivery records. Market data and private files should remain local. Never redistribute broker quotes without permission.
- Run `python -B -m unittest discover -v`, `python -B Check.py` and `node --check frontend/js/app.js`. Provider calls in tests are mocked. Run `python -B terminal.py --source demo --snapshot` to regenerate the fictional walkthrough. The original single-file prototype is separate. Its CLI uses desk.py. Prefer terminal.py for this edition.
- Keep generated market reports, trading records and local credentials out of public commits.
