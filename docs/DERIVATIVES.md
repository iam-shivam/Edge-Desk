# Derivatives lab

Open **Sample.html** for an interactive offline example. For the calculator and CSV import, run **PaperDesk.cmd** on Windows, then visit [Derivatives lab](http://127.0.0.1:8787/#derivatives). The launcher starts the demo with Python and SQLite. Docker, Redis, a broker account and API keys are optional. The lab has no order button and never writes to the trading ledger.

On other platforms, run these commands in a Python 3.11+ virtual environment.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

## Try a five-minute walkthrough

1. In **Chain & Greeks**, start with NIFTY, the 13 January 2026 fictional expiry and strike ₹25,000. The call premium of ₹218.21 implies about 14.962% volatility. Change to the put. Watch the sign of delta.
2. In **IV surface**, choose a cell. The chart on the right shows IV across strikes for that expiry and across expiries for that strike. Change between calls, puts and the mix of out-of-the-money sides. Colors scale to the displayed observations.
3. In **Strategy payoff**, select **Bull call**, change both quantities, enter the number of underlying units per contract and set a total cost. Move the expiry spot slider across the break-even. Compare the result to **Long call** and **Iron condor**.
4. In **Volatility models**, pick an equity. Compare each next-session forecast with the performance of the same method over the 63 previous sessions. A favourable score on that window cannot establish a durable advantage.
5. In **Calculator**, change IV or yield and reprice a single long option. Switch to **IV from premium** to invert a price. Calculations here have no effect on the other views.

Select **Review in Portfolio risk** in the strategy builder to transfer your draft to [Portfolio risk](RISK.md). Only **Save & calculate** persists the selected leg assumptions and entry prices, including any leg values derived from a private CSV. Reloading clears the original import from the browser. Saved portfolio versions remain in your local database.

## Three independent quote sources

- **Synthetic example** uses reproducible fictional premiums, 17 strikes and five maturities per index. The generator prices a hypothetical skew and term curve and rounds premiums to paise before reinverting. The dates, strikes, levels and rate assumptions are examples. They do not establish which contracts the exchange lists. Both saved HTML reports include these fictional chains, including the report with public equity histories.
- **Monetry / Angel One** uses the local Monetry service on port 8810 and its authenticated nearest-expiry snapshot. After setup, run `python -B paper_api.py --source monetry` instead of the demo. The lab uses the spot and positive last-trade premiums received with that chain. The clock is the retrieval time in IST because the adapter lacks individual exchange timestamps. The view flags fetches older than five minutes. Last trades can be stale or asynchronous even after a fresh fetch. A single chain has only a smile. Missing data never triggers a switch to fictional quotes. The existing **Options flow** view retains the feed's reported IV and OI.
- **Your CSV** handles a single snapshot for one index. Select the matching index, spot, local IST timestamp and annual assumptions. Use UTF-8, a header and at most 400 strike-expiry rows across 24 maturities, up to 64 KiB. Blank premiums mean missing quotes. Supply at least one positive INR premium per row. Repeated keys, malformed rows, non-finite values, zero or negative quotes and expired contracts are rejected. The server returns derived values without storing the file or adding it to saved reports. Use **Manage CSV → Forget CSV** or reload the page to clear the import.

Try [chain.example.csv](../examples/chain.example.csv) with **NIFTY**, spot **25000**, **2026-01-06 15:30 IST**, annual rate **6%** and dividend yield **1.2%**. The file has 27 fictional observations over three maturities. This is the required format.

```csv
expiry,strike,ce_ltp,pe_ltp
2026-01-13,25000,218.21,195.21
```

Keep private exports outside the repository. Check units and actual contract specifications before interpreting any result. The importer does not verify data provenance, trading calendars, lot sizes or synchronized quote times.

## Pricing and surface

The model uses European exercise, continuous dividend yield, constant volatility per contract, continuously compounded rates and ACT/365 fixed. Expiry is assumed at 15:30 IST on the supplied date with fractional time remaining. The illustrative default rate and yield are 6% and 1.2%. Use your own inputs in the calculator and CSV import. See [NSE NIFTY contract specifications](https://www.nseindia.com/products-services/equity-derivatives-nifty50) and [OIC on option inputs and sensitivities](https://www.optionseducation.org/advancedconcepts/volatility-the-greeks).

[`option_math.py`](../edgedesk/derivatives/option_math.py) takes decimal fractions and years. The FastAPI boundary takes percentages and calendar days. All premiums and model prices are rupees per underlying unit. Delta measures premium change per ₹1 spot change. Gamma measures delta change per ₹1. Theta is per elapsed calendar day. Vega and rho are per one percentage point of volatility and rate respectively. These local sensitivities change with the inputs.

The solver brackets total standard deviation and bisects until the model reprices the quote. It checks discounted European price bounds and numerical precision. An unreliable inversion leaves the observed premium visible with no IV or Greeks. A missing premium remains blank. The discrete surface shows the union of observed strikes against observed expiries with no interpolation, extrapolation or arbitrage smoothing. OTM uses puts below spot and calls at or above spot. Sparse quotes, wide spreads and inconsistent last trades can distort the surface. A valid price for one contract does not imply cross-strike or calendar consistency.

## Strategy mechanics

- One to six buys and sells, all on the selected index and expiry. The multiplier starts at one unit. Verify the applicable lot size separately. The signed exposure is direction times quantity times multiplier. Premium edits set your entry cost. Greeks always use the chain snapshot and are unavailable if any leg lacks the necessary sensitivity.
- At expiry, compute intrinsic value per unit less the entered premium, multiply by signed exposure and sum across legs. Subtract the total cost once. The slider controls only the displayed range. Extrema, unlimited tails, point break-evens and zero-profit intervals use the entire nonnegative underlying domain and the slope beyond the last strike.
- A new quote can refresh chain marks without rewriting entry premiums. Changing the index, expiry, quote source or imported snapshot resets the builder when that new context is opened. Choose a preset again to use its latest quotes.
- Payoffs ignore early liquidation, spreads, margin, financing, slippage and taxes unless reflected in your prices or flat cost. The chart represents expiry P&L. It cannot predict the probability of profit, mark-to-market risk or a broker's required capital.

## Volatility research

[`vol_models.py`](../edgedesk/derivatives/vol_models.py) uses 316 aligned adjusted closes for each stock. Quant lab rejects gaps detected across its six calendars. The first 252 log returns are for calibration and the last 63 are held out. All three zero-mean methods forecast the next session before receiving that return. A separate final forecast has no observed outcome. Annualization uses 252 trading sessions.

| Method | Rule |
| --- | --- |
| Historical 20 | Root mean square of the 20 most recent returns. |
| EWMA | Daily variance update with decay 0.94 following the [RiskMetrics technical document, section 5.4](https://www.msci.com/documents/10199/5915b101-4206-4ba0-aee2-3449d5c7e95a). |
| GARCH(1,1) | Fit a variance-targeted Gaussian quasi-likelihood by a bounded grid and local refinement. Coefficients stay fixed through evaluation. The intercept is training mean square times one minus persistence. The shock and variance weights are nonnegative and sum to less than one. See [Bollerslev, 1986](https://public.econ.duke.edu/~boller/Published_Papers/joe_86.pdf). |

The chart compares annualized volatility with scaled absolute returns, a noisy daily proxy. Scores average `log(h) + r²/h` for forecast daily variance h and observed log return r. A floor of 1e-12 protects division. Lower QLIKE is better within the same stock and evaluation sample. Negative scores are possible. See [Patton on noisy volatility proxies](https://public.econ.duke.edu/~ap172/Patton_vol_proxies_JoE_2011.pdf). These forecasts describe individual equities. They cannot establish whether an index option is expensive. No historical option P&L or tradable signal is inferred.

## API and verification

Both JSON POST routes require the loopback Paper Desk host, application/json and the `X-Edge-CSRF` value from `GET /api/v1/paper`. Keep that token inside your local app. There are no order idempotency keys or ledger writes for these calculations.

- `POST /api/v1/derivatives/price` accepts `{"kind":"CE","spot":25000,"strike":25000,"days":7,"rate":6,"dividend":1.2,"iv":15}`. Replace `iv` with `premium` for inversion. Returns model price, annualized IV and five Greeks.
- `POST /api/v1/derivatives/chain` accepts `symbol`, `spot`, `rate`, `dividend`, local `as_of` such as `2026-01-06T15:30` and `csv_text`. It returns sorted expiries and strikes with separate call and put observations. Invalid requests return 422 and oversized requests can return 413.
- `GET /api/state` includes `derivativeExamples`, `options[SYMBOL].analytics` for available Monetry chains, and `quant.vol_models` when daily research is complete.

Run the following from the project root. Node is only needed for the JavaScript tests.

```sh
python -B -m unittest tests.python.test_option_math tests.python.test_derivatives tests.python.test_vol_models
node tests/js/test_payoff.cjs
python -m pip install -r requirements-test.txt
python -B -m unittest tests.python.test_derivatives_api
```

Tests exercise [QuantLib reference prices](https://github.com/lballabio/QuantLib/blob/master/test-suite/europeanoption.cpp), put-call parity, finite differences for Greeks, IV round trips and bounds, IST cutoffs, gaps, duplicate rows, leakage, payoff tails, costs and unchanged paper account state.
