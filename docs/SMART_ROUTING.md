# Smart routing across fictional exchanges

Open **PaperDesk.cmd** or **TeamDesk.cmd** with the demo source, then select [Smart routing](http://127.0.0.1:8787/#routing). There is also a [read-only walkthrough](../Sample.html#routing). No broker credentials, network market data, Redis service or Docker container are required.

The command-line alternative uses the same FastAPI application.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

SQLite is the default. Existing PostgreSQL workspaces can use the same service. Back up a paper workspace before upgrading. This change reuses migration 0017, the financial journal and the transactional outbox. Once a workspace contains routed orders, replay it with code that understands these new events.

The [liquidity and surveillance extension](IMPACT_SURVEILLANCE.md) adds migration 0018, a fourth **Liquidity aware** priority, preview cost against midpoint, and a journaled response to paper fills. Each venue now replenishes gradually after a trade. The liquidity tab shares this feed.

## Try the simulator

1. Select RELIANCE, Buy, 12 shares and Lowest cost. Use the suggested limit or edit it. **Preview split** checks the complete order against account limits and shows estimated fills and venue fees. Changing an input clears the preview.
2. **Route paper order** checks fresh depth under the account lock and reserves the entire parent. The actual split can change between preview and submission. Each venue gets a separate limit IOC child. IOC cancels a child's unfilled remainder immediately. The parent can send the outstanding quantity in a second pass.
3. Inspect the parent, child IDs, fill VWAP, slippage and confirmation state. Expand **Why these venues?** for each pass, selected levels, delays, assumptions, skipped venues and quote ages. **Execution quality** identifies each child. **Paper desk** shows the associated ledger.
4. Set one venue to **Outage** or **Freeze quotes**. The ladder excludes that venue and displays its last quote dimmed. A gap of over five seconds also makes an existing stream ineligible. Restore **Online** when finished. Venue settings persist by workspace and symbol.
5. For a lost confirmation, set A to **Lose ACK**, select **Fastest venue**, and buy one share inside the price limit. Observe UNCONFIRMED followed by RECOVERED. Check the original fill and debit. **Verify all venues** compares the three independent streams with settlement replay and tests ledger integrity.
6. Select a venue in **Venue replay** and choose **Load event**. Use the slider, Previous and Next to inspect prices and prints. The timeline is read-only. Choose **Latest** to return to its current head.

The original **Market depth** and **Algo execution** screens retain their single book. They use the same paper cash, holdings, limits and halt control as the router. This phase supports direct routed limit orders. It does not forward scheduled TWAP, VWAP or other legacy children to these venues.

## Simulation assumptions

The displayed venues are fictional. All quote grids reference the account's current simulated mark. Each has its own price-time queue, sequence, snapshots, synthetic flow and simulated delay. Active subscriptions and pending orders drive one-second quote refreshes, which replace external quotes. The worker checks for due children approximately every 50 ms. Actual arrival can be later under load or after a restart.

| Venue | Tick | Fee on turnover | Simulated delay | Assumed fill probability |
| --- | ---: | ---: | ---: | ---: |
| A | ₹0.05 | 32 ppm | 180 ms | 99% |
| B | ₹0.10 | 7 ppm | 740 ms | 94% |
| C | ₹0.01 | 64 ppm | 375 ms | 97% |

The router excludes unavailable books, filters by the original gross limit and ranks individual levels before grouping the selected shares into one child per venue per pass. With price in paise, the buy score is price plus modeled fee. For a sale it is negative price plus modeled fee. The lowest score wins.

- **Lowest cost** uses the fee-adjusted score.
- **Balanced** adds a fictional penalty of 0.01 paise per millisecond plus 0.5 paise per percentage point below a 100% assumed fill probability.
- **Fastest venue** ranks latency first, then cost. Ties prefer higher assumed fills, shorter delay and finally venue ID.

The implementation uses integer millionths of a paisa for ranking and rounds fees to paise per child. Fill percentages are model inputs. The matcher uses actual simulated depth at arrival and can produce a partial or zero fill. Venue fees are comparison estimates only. The ledger posts gross paper consideration, and the existing Trades & charges report keeps its own separate fee assumptions. A preview cannot guarantee a fill or predict the best live exchange.

## Recovery boundaries

Every route has one reservation. Parent quantity, child postings, pending legs and stock locks reconcile after every accepted command. An order cannot bypass the account's per-order cap by splitting. Pending buys reserve cash at the protective limit. Pending sales lock stock. A halt or cancellation releases unfilled commitments. There are at most twelve active or unconfirmed routes per account.

The existing SQL account lock serializes concurrent workers. Each attempt uses a stable internal key derived from account, parent and slot. A committed child updates the OMS, financial entries, exchange journal and outbox in a single transaction. A rolled-back dispatch has no effect on either book. On restart the worker restores venue streams and finds pending parents in the account snapshot.

For lost acknowledgements, the simulated exchange has already committed an execution. The worker waits three seconds, checks its original receipt, venue prints and child totals, and records confirmation without submitting a new trade. A missing or inconsistent record blocks that symbol. The router never reallocates unconfirmed quantity. After all legs resolve, it may allocate the remaining shares once more while excluding failed or partially filled venues. Any final remainder is cancelled.

The journal key is scoped by account plus an internal instrument key such as `@B:INFY`. Reserved prefixes cannot be submitted as watchlist symbols. The unprefixed instrument retains the legacy stream. A paper quote update resets relevant venue ladders without changing other symbols.

## API

Use the existing authenticated workspace path and the prefix `/api/v1/paper/routing`. Mutations require the usual CSRF header and a fresh `Idempotency-Key` per intent. Retry an uncertain request with the original key and body. Preview requires CSRF but writes no command.

| Request | Purpose | Team permission |
| --- | --- | --- |
| GET `?symbol=INFY` | Read venue quotes, consolidated depth, account capacity and recent decisions | Book reader |
| POST `/preview` | Price a proposed paper split and check the parent budget | Book reader |
| POST to the prefix | Start a routed order | Trader or admin |
| POST `/mode` | Simulate a venue condition by symbol | Risk manager or admin |
| GET `/replay?symbol=INFY&venue_id=A&at=1` | Read one historical frame | Book reader |
| GET `/verify?symbol=INFY` | Replay and reconcile venue prints | Book reader |
| WebSocket `/ws/v1/routing?symbol=INFY` | Receive full sequenced snapshots of all three venues | Book reader |

Sample preview or order body, using whole shares and integer paise

```json
{"symbol":"INFY","side":"BUY","qty":9,"price":148051,"policy":"BALANCED"}
```

Sample venue condition

```json
{"symbol":"INFY","venue_id":"A","mode":"ACK_LOSS"}
```

Policies are `COST`, `BALANCED` and `SPEED`. Venue modes are `OPEN`, `OFFLINE`, `STALE` and `ACK_LOSS`. Cancel remaining quantity through the existing `POST /api/v1/paper/cancel` with the parent order ID. Neither the browser nor the API accepts arbitrary venue URLs, prices for individual child orders or client-supplied fills.

## Run focused checks

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_venue_policy tests.python.test_routing
node tests/js/test_routing.cjs
```

Tests cover both sides of the book, tick and quantity invariants, ranking, outage failover, stale quotes, independent replay, a rollback during dispatch, an acknowledgement lost across restart, competing workers, immutable evidence checks, cash and inventory release, and WebSocket access. The PostgreSQL test job uses temporary per-test schemas. The browser sample uses fictional data only.
