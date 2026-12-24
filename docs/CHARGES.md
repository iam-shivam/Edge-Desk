# Estimating charges for paper trades

Use one schedule for all the fills in a paper account on one IST trade date. Pick **delivery** or **intraday** for NSE cash equity shares and review the rates before comparing a statement. This estimates the cash effect of fees without changing orders, cash, positions or settlement records. Dates identify the trades. Rates come from the selected settings, so backdated runs need the rates for that date.

## Editable examples

These presets use a retail brokerage example reviewed on 24 December 2026. Check the [NSE table of levies](https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies) for SEBI fees, GST, securities transaction tax (STT) and stamp duty. The brokerage example, displayed NSE transaction rate and GST base follow [Zerodha's equity charges](https://zerodha.com/charges/). Each broker, account type and contract note can differ.

| Setting | Delivery | Intraday | Applied to |
| --- | ---: | ---: | --- |
| Brokerage | 0% | 0.03% | Combined fills of each executed order |
| Brokerage cap | Disabled | ₹20 | Each order on the selected day |
| STT on purchases | 0.1% | 0% | Buy value |
| STT on sales | 0.1% | 0.025% | Sell value |
| Stamp duty | 0.015% | 0.003% | Buy value only |
| Exchange fee | 0.00307% | 0.00307% | Gross purchases plus sales |
| SEBI fee | 0.0001% | 0.0001% | Gross purchases plus sales |
| GST | 18% | 18% | Brokerage plus exchange and SEBI fees |

For a delivery purchase of 100 shares at ₹100 each, the example estimates ₹10 STT, ₹1.50 stamp duty, ₹0.31 exchange fee, ₹0.01 SEBI fee and ₹0.06 GST. The total is ₹11.88 and net cash is −₹10,011.88. For an intraday order filled in two purchases of ₹60,000 and ₹40,000, percentage brokerage would be ₹30. The ₹20 cap applies once, allocating ₹12 and ₹8 to the fills.

## Precision and interpretation

- [The calculator](../edgedesk/settlement/charges.py) uses integer paise and rounds half up. Brokerage rounds after combining partial fills, then applies the order cap. Exchange, SEBI and stamp amounts round once per day to paise. GST uses the sum of rounded eligible charges.
- The model estimates STT on each symbol's gross buy and sell values separately. It rounds each result to paise and the combined daily amount to the nearest rupee, with 50 paise rounded up. See [NSE's calculation method](https://nsearchives.nseindia.com/content/circulars/cmtr5588.htm) for the rounding sequence and [Zerodha's STT guidance](https://support.zerodha.com/category/account-opening/resident-individual/ri-charges/articles/how-is-the-securities-transaction-tax-stt-calculated) for rupee rounding. The older NSE circular's rates are historical.
- For each fee, the engine distributes whole paise proportionally to the eligible fills. Leftover paise go to the largest fractional remainders, with ties decided by fill ID. Each column adds up to its total even when partial fills arrive in a different order. Changing the day's fills can change individual allocations.
- Gross turnover adds purchases and sales. Net cash subtracts purchases and charges from sale proceeds. An open position makes this different from profit or loss. A broker may allocate fees differently across individual trades. Compare the daily totals before investigating a one-paise difference.

The estimate assumes one product for the day. It does not infer actual delivery, net offsetting trades or reproduce a clearing corporation's netted volume-weighted STT basis. A day containing both delivery and intraday trades, or purchases and sales at different prices, can differ from the contract note. The estimate excludes separately itemised IPFT, depository charges, delivery minimums, interest, special plans and income or capital gains tax. Use contract notes and ledger entries for actual amounts. This paper tool cannot produce a tax return.

## Reproduce a calculation

Run from the project root with the Python standard library. No Docker, broker credentials or market feed are needed.

```python
from edgedesk.settlement import charges

schedule = charges.presets()["delivery"]
trade = dict(id="1-1", order_id=1, trade_date="2026-04-02",
             symbol="TEST", side="BUY", qty=100, price=10_000, amount=1_000_000)
report = charges.calculate([trade], schedule)
assert report["totals"]["total"] == 1_188
assert report["totals"]["net_cash"] == -1_001_188
```

The Python and API settings use integer parts per million for keys ending in `_ppm`. For example, 0.03% translates to 300 ppm. The exchange rate uses parts per billion to preserve smaller fractions, so 0.00307% translates to `exchange_ppb=30700`. The engine accepts rates between 0% and 100%. The `brokerage_cap_paise` setting accepts 0 through 100,000,000 paise. Zero disables the cap. Set `brokerage_ppm` to zero to disable brokerage.

Run `python -B -m unittest -v tests.python.test_charges` to check the examples, rounding boundaries, custom schedules and allocation across partial fills.
