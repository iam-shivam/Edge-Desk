# Market depth and the simulated exchange

Phase 3H.1 adds a price-time matching engine. Phase 3H.2 streams ten price levels per side and a trade tape to the [Market depth tab](http://127.0.0.1:8787/#depth). All participants supplying liquidity are fictional. The simulator never connects to a broker, submits a live order, or claims to reconstruct an exchange queue from candles.

## Try it locally

Start **PaperDesk.cmd** on Windows or use an activated Python 3.11+ environment from the project root.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

Open **Paper desk → Market depth**. SQLite is the default. Docker, PostgreSQL, Redis and brokerage credentials are optional. The research server and [Sample.html](../Sample.html#depth) cannot submit orders. Use the demo source for the interactive exchange. Live and delayed scanner sources reject both the depth feed and exchange orders.

1. Select a symbol and watch best bids, asks, spread and recent trades change. Switch to **Depth curve** to compare cumulative quantities by level. The centre represents the best prices. The horizontal axis counts levels.
2. Choose **Buy**, **Market**, **IOC** and a few shares within the order limit. Check the visible fill estimate, then place the paper order. Several makers can fill a single order. The tape marks your fills with an order number and an arrow for the incoming side.
3. Choose **Limit** and **GTC**. Enter a price below the best bid and submit. A dot identifies a price containing your shares when it is within the ten displayed levels. The order remains accessible in **Exchange orders** even outside that range.
4. **Replace** sets a new remaining quantity and loses queue priority. A concurrent fill invalidates the edit. **Cancel** releases the remaining reservation. The original order and its fills stay in history.
5. Open **Paper desk** to inspect positions, reserved cash and the order's ledger entries. Use the ledger verification and [Settlement](SETTLEMENT.md) views to replay the account. The [trade reconciliation](TRADE_RECONCILIATION.md) export includes each execution separately.

This demo uses the same persistent demo account as Paper desk. A simulated trade affects its balances and downstream reports. For disposable experiments use a separate local checkout with an empty `local/` directory or a separate Team Desk account.

## Matching policy

| Instruction | Behaviour |
| --- | --- |
| Limit | Match at the resting maker's price, within the limit. Buy orders take the lowest ask first and sell orders take the highest bid first. |
| Market | Consume available contra liquidity immediately. The order cannot rest. |
| GTC | Rest unfilled limit shares until executed or cancelled, including across a service restart. |
| IOC | Execute what is available immediately, cancel the remainder and release unused funds or shares. |
| FOK | Execute the entire quantity immediately or reject the whole request without consuming liquidity. |

Prices are integer paise and quantities are whole shares. The minimum price increment is one paise. Simulated makers normally quote at five-paise intervals on either side of the paper mark. These are training assumptions. Time priority uses a per-symbol sequence. Partial fills retain their place. If an incoming order would execute against any order from its own account the entire incoming order is rejected. Simulated makers can trade with each other.

Limit buys reserve quantity times limit. Market orders use the existing paper mark for the initial risk check. The [order manager](../edgedesk/trading/oms_core.py) checks actual fills, cash, long-only inventory, exposure and order limits. An execution failure rolls back the entire instruction, including the cancellation part of a replacement. Orders remain subject to the paper halt and risk controls.

The paper quote remains the valuation mark. Its single-quote volume pool is independent of the depth book. Simulating a quote recentres the fictional makers and leaves depth orders in their queue. An update never fills a depth order through the legacy quote matcher. The prices shown in the ticket are estimates from displayed levels. Liquidity can change before the server receives the order.

## Streaming and persistence

Each workspace runs one matching lane per application instance. Use the existing one-worker launcher. A worker generates orders once per second for instruments with subscribers or working orders. Closing a tab leaves working orders eligible for fills while the service runs. Offline time does not create fills.

The server records its external queue with account commands and reconstructs resting customer orders from the locked account. SQL commits the account snapshot, journal, receipt and [outbox](OPERATIONS.md) together. A retry with the original key and request returns the original decision even after prices move. A reused key with different instructions returns a conflict. Each execution receives a distinct settlement reference using revision, order and leg. The original single-quote reference format is unchanged.

[Exchange recovery](EXCHANGE_RECOVERY.md) now persists synthetic-only changes, queue priorities and the recent tape separately from the paper ledger. A restart restores the latest valid checkpoint and remaining events, then begins a fresh WebSocket session. The durable cursor identifies the replay position. See [Execution quality](EXECUTION_QUALITY.md) for fill analytics. Back up existing paper accounts before the automatic 0017 migration.

## API

All routes belong to the existing loopback service. In Team Desk, use the active workspace prefix and authenticated session. Traders and administrators may place, replace and cancel orders. Risk managers and auditors can observe. Analysts and bearer API keys cannot use this interface. Keep session cookies and CSRF tokens private.

| Route | Contract |
| --- | --- |
| `GET /api/v1/paper/depth?symbol=INFY` | Snapshot, available symbols and request CSRF token. |
| `GET /ws/v1/depth?symbol=INFY` | WebSocket upgrade from the same origin. Receive only. |
| `POST /api/v1/paper/exchange` | Submit a ticket. Include `X-Edge-CSRF` and a unique `Idempotency-Key`. |
| `POST /api/v1/paper/cancel` | Existing cancellation endpoint. Send the order ID. |

Example for a limit order at ₹1,400.00 per share

```json
{"symbol":"INFY","side":"BUY","kind":"LIMIT","qty":2,"price":140000,"tif":"GTC"}
```

To replace, also supply `replace_id` and `expected_filled` for the original order. The symbol and side must match. For market orders omit `price` and choose IOC or FOK.

The first message is a full snapshot. A delta includes the session, symbol, previous sequence, current sequence and changes. Upsert bid and ask rows by integer price, remove zero quantities, then sort bids descending and asks ascending. Other supplied fields replace their previous values. A sequence gap triggers a new snapshot. The browser reconnects with backoff, disables submission while disconnected and lets the user retry an unconfirmed request using the same key.

## Verification

```sh
python -m pip install -r requirements-test.txt
python -B -m unittest tests.python.test_matching tests.python.test_paper_api tests.python.test_team
node tests/js/test_exchange.cjs
```

The deterministic tests exercise FIFO, partial execution, immediate policies, self-trade prevention, conservation of quantity, price ordering, reservations, retries, settlement, recovery and stream authorization. No exchange feed is required.
