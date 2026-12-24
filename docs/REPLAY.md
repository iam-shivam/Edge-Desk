# Phase 3E.3 · Market replay

Start **PaperDesk.cmd** and open [Market replay](http://127.0.0.1:8787/#replay). This starts one Python process with SQLite. Docker, PostgreSQL, Redis and a broker login are optional. The simulation uses its own cash, shares and orders. No historical trade reaches a broker, the live tape, the existing paper ledger, alerts or saved risk portfolios.

A fresh start applies the additive Alembic migration `0003_replay`. Back up an existing local database with the service stopped before upgrading. **Sample.html** has a self-contained fictional playback with a scripted order sequence. Play, pause, seek and inspect charts offline. For editable orders, CSV imports, stress parameters and saved runs use the FastAPI dashboard.

## Five-minute walkthrough

1. Start with the fictional RELIANCE example. The dashboard opens partway into the session to make the chart easier to inspect. **Start** rewinds to the first completed candle. Opening another session begins there too.
2. Queue a market buy for 10 shares, then step **+1**. Compare the order, the execution price and the fee under **Fills**. Use the chart crosshair or keyboard arrows to inspect prices, equity and drawdown.
3. Play a few bars, pause and sell part of the position. A sell can only use unreserved shares. Try a limit away from the market and cancel it under **Orders**.
4. Under **Stress tests**, put the shock bar after your entry. Try a −5% price gap and 10% remaining volume. The chart stays on the original market. The results table compares that baseline with the same instructions under alternate conditions.
5. Choose **Save run** to explicitly retain the complete session and instructions in the local database. Rewind before an action and step forward to repeat the original path. To change that path use **Discard later actions**. The saved version is unchanged. Use **Saved runs** to restore it.
6. Under **Settings**, adjust capital, costs, participation, latency and the loss threshold. Select an automatic strategy or compare the rules under **Strategies**. Switching from manual orders to an automatic rule asks before clearing existing instructions. Saved runs remain available.

## Sources

| Choice | Behavior |
| --- | --- |
| Fictional demo | Six watchlist stocks with 30 deterministic sessions each. The offline preview uses RELIANCE on 14 February 2025. |
| Scanner | Reuses complete days in the existing scanner response. Public mode uses Yahoo Finance. The Kite and Monetry options require their existing provider sessions. The scanner keeps up to 31 returned days per stock in memory. |
| Import CSV | One private five-minute session for the selected watchlist stock. No network lookup. Use [replay.example.csv](../examples/replay.example.csv) for a fictional RELIANCE test. |

For actual public history, stop the running demo and start the service from the Edge Desk directory using the prepared environment.

```powershell
.\.venv\Scripts\python.exe -B paper_api.py --source public
```

Open [Market replay](http://127.0.0.1:8787/#replay), choose **Change session → Scanner** and select an available stock and day. Use **Refresh list** after the data worker completes. The default view always labels its fictional session. A missing provider day never silently substitutes fictional quotes. A later scanner update cannot change an already opened session.

The supported schedule is 75 consecutive five-minute **bar starts** from 09:15 through 15:25 IST on a weekday. The final candle must have closed by the server clock. This convention follows the regular cash session in [NSE market timings](https://www.nseindia.com/market-data/market-timings). There is no separate holiday or special-session calendar. Auction sessions, gaps, partial days and weekends are excluded. Provider data can contain revisions and corporate-action discontinuities. Apparent continuity does not establish source quality.

### CSV contract

Use a UTF-8 file up to 32 KiB, exactly one header and 75 data rows in chronological order. The first row below illustrates the format.

```csv
time,open,high,low,close,volume
2025-02-14T09:15:00+05:30,1500.00,1505.00,1498.50,1503.00,30000
```

Use rupees from 0.01 through 1,000,000 with up to two decimals. The timestamp may omit the seconds and IST offset. Times without an offset are local IST. Volume is an integer share count. Zero is supported. The importer rejects inconsistent OHLC, missing or duplicate bars, unsupported offsets, mismatched headings and incomplete sessions. It does not independently verify the stock symbol, corporate actions or data rights.

## Execution assumptions

- Each frame includes only completed candles through the cursor. Orders submitted after candle N can fill no earlier than open N + 1 + additional delay. The execution record uses the opening timestamp, and the cursor reports the completed bar's closing time. The chart labels use opening times. At 1× the target is one bar per second plus local computation time. Playback pauses when the document becomes hidden.
- Quantities are whole shares, long-only. Working buys reserve estimated cash including fees. Sells reserve shares. At a gap, the engine checks affordability again and can cancel an order if the fill plus remaining commitment would exceed available cash.
- Each open has one FIFO capacity shared across buys and sells. The estimate is the previous completed candle's volume times the participation fraction, rounded down. The estimate avoids using the current bar's eventual volume. It cannot reconstruct exchange depth, spread, queue priority or tick order.
- Market orders use the eligible open adjusted adversely for slippage. A limit fills only when the adjusted open satisfies the limit. A stop triggers only on an eligible open at or beyond its threshold and stays triggered when liquidity is unavailable. Intrabar highs and lows cannot trigger fills. A bar crossing a price intrabar may therefore show no fill.
- The ledger uses integer paise. Prices and proportional fees round half up. Buy fees enter the average acquisition basis and sell fees reduce proceeds. The fee input is a simplified cost model, excluding any charges that you have not represented. Cash includes reserves. Equity equals cash plus held shares marked to the latest close. Open orders expire after the final bar. Holdings stay marked to the last close without an invented closing trade.
- The daily loss cutoff compares starting cash with equity at each opening, after a fill and at the close. Once breached, it cancels working buys and blocks further buys. Exits remain possible. The drawdown display uses completed closes and initial capital. A temporary intrabar loss can be absent from that series.
- The optional chart VWAP is a bar approximation using typical price and observed volume. The simulator never places a trade from the chart.

### What the two comparisons mean

**Strategies** recomputes decisions on each revealed prefix. Rules use the same share size, fees, capital and execution constraints. Buy and hold queues one buy after the first completed candle. Opening range buys after a close above the highest high of the first six candles and exits after a close below their high/low midpoint. The trend rule buys on the first positive three-bar versus nine-bar moving-average spread and exits when that spread becomes nonpositive. These rules try one entry per session. At exit they cancel any unfilled entry remainder and sell only filled shares. Rule results and manual results may use different position sizes. One session cannot establish profitability.

**Stress tests** holds the baseline order instructions fixed. It reruns the simulator and compares P&L, drawdown, fills, fees, closing shares, rejections and buy locks.

| Scenario | Change |
| --- | --- |
| Price gap | Multiply prices from the chosen open onward by one plus the specified percentage change. |
| Liquidity | Retain a percentage of each bar's original volume from the selected bar. The previous-volume rule transmits this shock one bar later. |
| Execution | Increase slippage and whole-bar latency throughout the session. |
| Combined | Apply all three changes together. |

Stress differences are counterfactual changes to execution and valuation. The original signal schedule stays fixed. Rejected sells remain visible if the disrupted buy was unable to fill. Negative impacts mean lower P&L than baseline. These scenarios have no assigned probability.

## Storage, isolation and API

Opened sessions use unguessable identifiers. The local process retains at most 32 opened sessions. The dashboard closes the prior session when switching. Refreshing the browser does not save unsaved changes. The archive is optional and stores normalized bars, source, date, cursor, settings, commands and original summary under the active source account. Keep the SQLite database or PostgreSQL schema private and save only data you may retain. Exports never include private archives or uploaded candles. The public preview is a fixed fictional example.

- `GET /api/v1/replay` returns available dates, default settings, the latest 50 archive entries, source and local CSRF token.
- All POST routes below share this prefix. Supply JSON and the local `X-Edge-CSRF` header. Keep session identifiers and tokens private. The service is designed for a single local user.
- `/open` takes `{"source":"demo","symbol":"RELIANCE","day":"2025-02-14"}`. For `csv`, replace the day with `csv_text`. For scanner data use `feed`. The result contains a session handle. It exposes no future bars.
- `/frame` reprices the specified prefix from scratch. Example body below. The price and capital inputs in JSON use paise. Percentages for participation and loss are basis points. Stress gap and volume are signed change and percent remaining respectively. A future command stays inactive until its selection point.
- `/save` takes the same body, rejects commands beyond the playhead, recomputes the report and returns an archive ID. Identical saves share one ID, including concurrent submissions. `/restore` takes an ID, checks the stored input digest and engine version, recomputes the summary and opens a fresh session. `/close` releases an in-memory handle. SQL writes only target the replay archive.
- There is no mandatory Redis service, extra package, new notification path or broker order API.

```json
{
  "session": "<session from open>",
  "cursor": 8,
  "commands": [
    {"after": 4, "action": "order", "kind": "MARKET", "side": "BUY", "qty": 10}
  ]
}
```

## Verification

```sh
python -B -m unittest tests.python.test_replay_data tests.python.test_replay_engine tests.python.test_market_replay
node tests/js/test_replay_chart.cjs
python -m pip install -r requirements-test.txt
python -B -m unittest tests.python.test_replay_api tests.python.test_replay_store
```

The suite checks future-price perturbation, simulated balances, partial fills, loss locks, immutable input tapes, archive restoration and schema isolation. The optional PostgreSQL tests use the disposable database setup from [CI](../.github/workflows/tests.yml).
