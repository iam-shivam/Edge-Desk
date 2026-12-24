# Edge Desk integration review

This edition keeps the default Python 3.11 service independent of broker logins. **Algo comparison** uses public, adjusted daily OHLC data. **NSE research** remains a separate, unadjusted informational view. Signals, simulated positions and private messages do not consume the new experiments or OpenAlgo quotes.

## Where to start

1. Open **Snapshot.html** or **Sample.html** and select **Algo comparison**. The sample is fictional. For a running service, use **Start.cmd** and select the same tab after daily history loads.
2. Select one stock and 252 or 756 trading sessions. Compare the three models with holding the same stock over the same dates. Inspect the equity curve, total net return, exposure, drawdown, and individual trades. A higher return can come with a much larger drawdown.
3. Check the cost stress and the nine-cell moving average table. One exceptional cell surrounded by much weaker results is a reason to investigate parameter sensitivity. Choosing the winner from this table and quoting its performance on the same data would bias the result.
4. Use **Strategy lab** for the separate walk-forward process. It selects from the original breakout, trend-pullback and mean-reversion rules in earlier windows. It does not validate the new comparison automatically.
5. Use **Market radar** or **Price structure** to toggle VWAP. Follow the **GoCharting** link to compare against an external chart. Confirm the exchange, ticker, interval and adjustments in the destination terminal.

## Decisions on the eleven projects

| Section | Official project | Decision and rationale |
| --- | --- | --- |
| Indian broker connectivity | [OpenAlgo](https://github.com/marketcalls/openalgo) | Implemented a read-only HTTP client for local MultiQuotes. OpenAlgo itself runs separately, with its own Python and broker setup. No vendor code bundled. |
| Independent execution check | [Backtrader](https://github.com/mementum/backtrader) | Implemented a standalone parity test for the moving-average signal and next-open fills. The optional dependency stays out of the web service. |
| Fast parameter research | [VectorBT](https://github.com/polakowo/vectorbt) | Implemented a small grid in the standard library. No VectorBT import. Consider the actual engine if many symbols and larger parameter sets justify the dependencies. Review its [Commons Clause licence](https://github.com/polakowo/vectorbt/blob/master/LICENSE.md) before product use. |
| Bias checks | [Freqtrade](https://github.com/freqtrade/freqtrade) | Used its [lookahead-analysis concept](https://www.freqtrade.io/en/stable/lookahead-analysis/) to compare earlier history prefixes against the full-series decision stream. No crypto bot installed. |
| Alternative backtesting service | [LumiBot](https://github.com/Lumiwealth/lumibot) | Defer. A second event and broker lifecycle would duplicate existing simulation and polling. Revisit for a specifically supported broker or asset. |
| Event-driven execution | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | Defer. Tick-level simulation requires suitable event data and an isolated compatible runtime. The [reviewed package](https://pypi.org/project/nautilus-trader/1.231.0/) requires a newer Python than the app uses. |
| Candle forecasting | [Kronos](https://github.com/shiyu-coder/Kronos) | Defer. A future experiment needs properly licensed, point-in-time data, frozen model weights, prediction timestamps and holdout tests against a simple benchmark. |
| Reinforcement learning | [FinRL](https://github.com/AI4Finance-Foundation/FinRL) | Defer. A simulator needs order constraints, turnover costs and realistic execution before policies can be meaningfully scored. |
| Multi-agent reports | [TradingAgents](https://github.com/TauricResearch/TradingAgents) | Defer. Existing deterministic notes and optional local summaries keep the personal bot simpler. A future analyst could link evidence to timestamps with no order permissions. |
| Crypto venue access | [CCXT](https://github.com/ccxt/ccxt) | Skip for this NSE cash-equity watchlist. Its exchange connectivity would serve a different market. |
| Crypto market making | [Hummingbot](https://github.com/hummingbot/hummingbot) | Skip. The current data lacks order-book events, queue position and inventory control needed for credible market-making experiments. |

The review covered repository metadata and upstream documentation. Only the optional Backtrader package was installed in a temporary test environment. No third-party trading bot was deployed. Licensing terms can change. Check the actual version before redistribution.

## How EPAT topics map to Edge Desk

[QuantInsti EPAT](https://www.quantinsti.com/epat-video-algo-course) is an educational programme. Its [published curriculum](https://www.quantinsti.com/EPAT) covers strategy development, statistics, execution, portfolio management and risk. The following are original implementations of common methods.

| Topic | Edge Desk implementation | Important boundary |
| --- | --- | --- |
| Trend following | Long when the 20-close average exceeds the 50-close average. The sensitivity table also checks 10, 20 and 40 sessions against 50, 100 and 150. | Whipsaws and cost sensitivity |
| Time-series momentum | Long when the latest adjusted close exceeds the close 63 sessions earlier. | This compares each stock with itself. Cross-sectional rotation would require a point-in-time universe. |
| Mean reversion | Enter below the 20-close mean minus 1.5 population standard deviations. Exit at or above that mean. | No stop or leverage. A declining stock can stay below the mean for months. |
| VWAP | Intraday cumulative sum of bar volume times (high + low + close) / 3, divided by cumulative volume. Session resets at the open. | Approximate five-minute benchmark. No tick-level execution or order slicing. |
| Portfolio optimization | [Quant lab](QUANT_LAB.md) compares equal weights, inverse volatility and constrained minimum variance on a common 126-session evaluation. | Long-only fractional holdings. Entry weights may drift. |
| Monte Carlo risk | Joint five-session return blocks, percentile bands, tail loss and maximum drawdown across 1,500 paths. | Calibration excludes the evaluation period. Scenarios rebalance daily before fees. |
| Pairs and statistical arbitrage | Frozen log-price regressions, simulated residual tests corrected for all pairs, spread and trade replays with next-close fills. | Diagnostic long/short results omit borrow availability, financing and margin. No paired orders. |
| Derivatives | Monetry nearest-expiry smile from available premiums, a multi-expiry CSV surface, Greeks and editable same-expiry payoffs. See [Derivatives lab](DERIVATIVES.md). | A historical options test needs timestamped chains and contract histories. Today's chain cannot reconstruct expired contracts. |
| Machine learning | No new models trained. | [NSE MCP terms](https://www.nseindia.in/nse-mcp) do not grant AI training or commercial rights. |

### Single-stock comparison conventions

- Inputs come from the existing Yahoo Finance daily chart path. Multiplying each day's open, high, low and close by adjusted close / close keeps the OHLC scale consistent. These are revised historical records, subject to vendor gaps and adjustments.
- Start with 100 in cash using earlier records to initialize indicators. At a session's open, take the state known at the preceding close. Hold zero or one fully funded fractional position. Exit at the following open when the condition turns off. Force any remaining position out at the window's last close. Hold cash at zero interest. Use no separate dividend credit.
- Costs are modelled as half the stated basis points on each side of a trade. The stress case adds 20 bp round trip, capped below 100%. Fees do not model every tax, spread, partial fill or liquidity constraint.
- Net return is cumulative. Drawdown uses daily closing equity from its high-water mark. Neither includes intraday adverse excursions. The six stocks were selected in advance for this app and are not an unbiased sample of the exchange.
- Experiments are descriptive, with no optimization of live alerts. The prefix tests check signal stability as future observations are added. They do not rule out revised prices, survivorship bias or every kind of leakage.

## OpenAlgo and GoCharting

The optional launcher **OpenAlgo.cmd** prompts for an API key in a private console. Start the trusted OpenAlgo service first on **127.0.0.1:5000** and log in with a supported broker. Stop the usual Edge Desk instance and open [port 8766](http://127.0.0.1:8766/) after launching. This avoids the [OpenAlgo WebSocket port](https://docs.openalgo.in/installation-guidelines/getting-started/windows-installation/environmental-variables) commonly used on 8765. This comparison launcher starts public mode without private bot delivery.

The only request is [POST /api/v1/multiquotes](https://docs.openalgo.in/api-documentation/v1/data-api/multiquotes) to a fixed loopback host. Check **Connections** or **Market radar** for LTP, bid, ask, spread and volume. Receipt time is local. Some brokers omit fields. No proxy or redirect is followed. The adapter does not save the key, expose it to the UI or cache prices in reports. Protect the key as potentially trading-capable. Enter it only if you trust the process listening on that port. OpenAlgo access is optional.

[GoCharting India](https://gocharting.com/in) opens in a separate tab with the selected symbol in a ticker parameter. If the site ignores the parameter, select NSE and the stock manually. External account and market-data entitlements apply. The [charting library terms](https://gocharting.com/docs/documents/GoCharting-Free-Charting-Library-Terms.pdf) have separate activation and attribution requirements. No charting library or market feed is embedded.

## Reproduce the independent check

From the project directory on Windows, use a separate environment.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install backtrader==1.9.78.123
.\.venv\Scripts\python.exe -B check_backtrader.py
.\.venv\Scripts\python.exe -B -m unittest discover -s tests/python -t . -v
```

An optional final argument to check_backtrader.py is a consistently adjusted daily CSV with headers Date,Open,High,Low,Close,Volume. Use ascending ISO dates. Both implementations trade one simulated share on a 20/50 moving-average state change and compare fill dates, side, opening prices and final holdings. This check omits fees and forced liquidation. It does not validate the other strategies, broker latency or achieved market returns.

During verification the 180-row synthetic case matched three simulated fills. The six separate 1,235-row daily series through 23 December 2026 produced 166 matching fills in total. Vendor corrections and rolling download dates may change counts. OpenAlgo contract tests used simulated responses. No authenticated account was queried.
