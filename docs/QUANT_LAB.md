# Quant lab

Open **Sample.html** for a fictional example or **Snapshot.html** for the last private public-data export. In the running dashboard select **Quant lab**. The four views share a single daily data pull. No broker session, model download or extra package is required.

## Using the dashboard

1. **Pairs** screens every two-stock combination. Select a table row to inspect its spread, training statistics and exclusion reasons.
2. **Stat arb** replays one spread on later dates. Compare the signal date with the entry date. A rejected pair remains visible as a diagnostic. A pair without an estimable positive hedge ratio has no replay.
3. **Portfolio** compares three long-only allocations. Select one to see its weights, net performance against equal weight and the common training correlation matrix.
4. **Monte Carlo** keeps the selected allocation. Pick 21, 63 or 126 sessions, enter a starting amount in rupees and select **Apply**. The amount only rescales the scenario table in the browser.

This lab has no path to an order, notification, bot call or paper fill. Zero passing pairs is a valid result. Review the date labels before interpreting any saved report.

## Data and reproducibility

- Public runs use adjusted daily Yahoo Finance closes for the six stocks in `research.SYMS`. This is independent of the raw NSE research, intraday scanner and broker feeds. Demo mode generates deterministic fictional data.
- Each symbol must have unique dates and positive finite closes. The service matches calendar dates without filling missing prices. An unmatched date inside a study window pauses that study. An unmatched newer date produces a warning. A trading day missing from every feed cannot be detected by this join.
- Pairs use the last 378 common closes. Portfolios and their scenarios use 380. The two studies use different training endpoints because portfolios reserve one closing price for execution. Their 126 evaluation marks end on the same dates.
- The running daily worker refreshes periodically. To reproduce a specific run, retain the original private export. Feeds can change their adjusted history. The watchlist was selected in advance of this run but is not a point-in-time index reconstruction.
- From a terminal in the repository root, use `python -B terminal.py --source demo --snapshot` for the offline example. Use `python -B terminal.py --source public --snapshot --cost 20` to test a 20 basis point round trip with public prices. Keep public-data reports private. Only the fictional example belongs in the repository.

## Pairs and statistical arbitrage

Fit the relationship `log(A) = intercept + beta × log(B) + residual` once on 252 closes. Symbols are ordered alphabetically. Report correlation of daily log returns separately. Standardize the subsequent spread by the training residual root mean square. There is no refit on the evaluation window.

The residual Dickey–Fuller statistic uses no extra lag or constant in the second regression. We simulate 3,999 independent Gaussian random-walk pairs, refit each relationship and estimate a lower-tail probability with a one-count correction. Seed 51024 is fixed. Multiply the probability by the number of pairs, capped at one. Require this adjusted p-value to be at most 0.05, a positive beta and a residual AR(1) half-life between 1 and 30 sessions. This is a simplified screen. Serial dependence, an inappropriate integration assumption or a structural break can invalidate it. The implementation does not test integration order or optimize lag selection. [MacKinnon on residual tests](https://www.econ.queensu.ca/working_papers/papers/qed_wp_1227.pdf)

For a positive-beta spread the diagnostic buys the relatively cheap leg and shorts the other after observing 2 ≤ |z| < 3.5. Fill at the next close, with one unit of gross exposure split in proportion to 1 and beta. The quantities remain fixed until exit. Exit on reversion to within 0.5 on the entry side or beyond the mean, an adverse 3.5, 20 sessions or the last close. The spread rules use the previous close. The time and end-of-sample rules close on schedule. The round-trip fee is split between actual gross entry and exit values. Each pair has independent capital. There is no aggregate pairs portfolio.

This is a hypothetical long/short accounting exercise. Overnight short availability, stock borrowing, collateral, financing, liquidity, exchange rules, taxes and realistic fills require separate modeling. Adjusted closes are research series. They are not executable quotes.

## Portfolio optimization

Estimate daily simple-return covariance over 252 returns. Use long-only weights summing to one and a 35% entry cap for the six-stock basket. Equal weighting provides a baseline. Inverse volatility redistributes excess above the cap. Minimum variance minimizes `wᵀΣw` with 10% shrinkage toward the diagonal using a bounded pairwise weight-transfer solver. Training volatility uses the original sample covariance for all allocations. [Markowitz formulation](https://docs.mosek.com/portfolio-cookbook/markowitz.html)

Buy fractional units at the next closing mark, hold through 126 returns and liquidate. Net wealth includes half the configured basis points on purchase and half on sale. Drawdown measures peak-to-trough loss using closing marks. Annualized volatility uses gross daily returns and 252 sessions. A single evaluation window cannot establish repeatability.

## Monte Carlo risk

The model draws 1,500 paths per allocation and horizon from overlapping five-session blocks of the same 252 training returns. A common seed of 42 makes paths comparable across allocations. Stocks share sampled dates. This preserves co-movement within a block. New shocks and long-lived regimes may be absent. [Lahiri on block bootstrap methods](https://doi.org/10.1214/aos/1018031117)

Scenarios rebalance daily at constant weights before costs. The historical portfolio chart holds fixed quantities after fees. These experiments answer different questions. The fan shows pointwise percentiles 5, 50 and 95. Loss frequency is the fraction finishing below the starting amount. Drawdown P95 is the 95th percentile of pathwise maximum drawdown. ES95 is the mean loss across the worst 5% of ending returns, displayed with a zero floor. [Acerbi and Tasche on expected shortfall](https://arxiv.org/abs/cond-mat/0105191)

## Engineering checks

From the repository root, run `python -B -m unittest discover -s tests/python -t .`, `node --check frontend/js/app.js` and `node --check frontend/js/quant.js`. The focused Python suites are `tests.python.test_quant_lab`, `tests.python.test_pairs_lab`, `tests.python.test_portfolio_lab` and `tests.python.test_risk_paths`. The dashboard consumes the `quant` field in the existing loopback `/api/state` response. Private exports embed the same data and scripts for offline use.
