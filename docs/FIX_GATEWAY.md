# FIX gateway and paper broker

## First test

From the Edge Desk root, run the following with Python 3.11 or later. On Windows, double-click `TestFIX.cmd` to see the same exchange of messages. No third-party packages, network feed, Docker or AWS credentials are needed for this check.

```sh
python -B -m edgedesk.trading.fix_gateway demo --quiet
```

Expected output

```text
PASS | FIX 4.4 loopback | INFY 100 ordered | 40 + 10 filled | 50 cancelled | 0 working
```

Omit `--quiet` for a full transcript. The test opens a temporary TCP socket on `127.0.0.1`, chooses a free port, exchanges messages through both sides of the socket, checks the replies and closes the listener. All instruments, prices and cash are fictional.

## Test the dashboard

Start `PaperDesk.cmd` or use the existing [Python setup](PAPER_DESK.md) with `python -B paper_api.py --source demo`. Open [FIX gateway](http://127.0.0.1:8787/#fix). The **Run TCP test** button performs the standalone scenario on a separate, disposable connection. The ticket and depth controls send FIX frames through the same codec, session and broker directly inside the application. They work without an open TCP listener.

The following steps use the default ticket. If you already placed orders, select **New session** and confirm the reset first. The book starts with ₹1,00,000.

| Step | Execution result | Available | Reserved | INFY shares |
| --- | --- | ---: | ---: | ---: |
| Log on | New session | ₹1,00,000 | ₹0 | 0 |
| Send paper buy | Buy 100 at ₹100.00 GTC, fill 40 | ₹90,000 | ₹6,000 | 40 |
| Send simulated flow | A simulated seller trades 10 more against the order | ₹90,000 | ₹5,000 | 50 |
| Cancel in Order lifecycle | Cancel the remaining 50 | ₹95,000 | ₹0 | 50 |

Select any message to see its raw fields and decoded tags. **Export tape** downloads the most recent 100 frames. The vertical bars in the transcript stand for the SOH separator byte. The export is for inspection. It cannot submit orders. The [offline sample](../Sample.html#fix) lets you step through a recorded version with no HTTP or TCP access.

Other checks

- After the first fill, select **Replace** and enter **60 total shares** at ₹100.05. The replacement carries forward 40 filled shares and buys the remaining 20 at the next price. The broker ID stays constant and the client ID changes. An invalid replacement leaves the working order intact.
- On a fresh session, try a 300-share INFY limit buy at ₹100. The ₹25,000 per-order limit rejects it. Check that cash and holdings are unchanged.
- Use **Query** to request order status and **Ping** to exchange a TestRequest and Heartbeat. The fictional exchange advances when an order or a simulated market order arrives. Prices do not track the actual exchange.

## Scope and architecture

```text
Dashboard ticket → FastAPI → typed command → FIX frame ┐
Local TCP client → asyncio loopback listener          ├→ Session → Broker
                                                     ┘              ↓
                                       Execution reports ← Paper OMS
                                                              ↓
                                          Price-time book + balanced ledger
```

- The [codec](../edgedesk/trading/fix_wire.py) validates one bounded SOH-delimited FIX 4.4 frame at a time, including body length, checksum, tag uniqueness and the supported header order.
- The [gateway](../edgedesk/trading/fix_gateway.py) checks logon, identifiers and message sequence before passing anything to the simulator. A broken frame closes the session. An unexpected sequence results in logout. The standalone server sends idle heartbeats, asks an inactive peer for a response and disconnects an unresponsive client.
- The [broker](../edgedesk/trading/fix_broker.py) maps client IDs to orders, validates instructions, rejects duplicate IDs and emits reports for individual fills. It reuses the existing [OMS](../edgedesk/trading/oms_core.py) and [price-time matcher](../edgedesk/trading/matching.py). The broker works in integer paise with whole shares, cash reservations, inventory checks and a ₹0.05 simulation tick. Fees and settlement are outside this exercise.
- The [FastAPI adapter](../edgedesk/trading/fix_api.py) keeps a private in-memory session per user in each workspace. Commands require a session ID, expected incoming sequence, CSRF header and idempotency key. Retrying the same instruction under the same key returns the current view without another fill. A changed instruction or stale view returns a conflict. In team mode only administrators and traders can access this tab. Start in demo mode. API keys have no FIX trading scope.
- Personal mode assumes one trusted local operator. Use a single API worker. Each app keeps up to 32 simulations. Dashboard sessions expire after 30 minutes of inactivity, and each session accepts up to 500 inbound messages. A reset or application restart clears the private session. Logging out of FIX freezes its final view. The simulator never writes into the primary paper portfolio, ledger or settlement records.
- The gateway has no live order adapter, broker credentials, upstream endpoint or external network binding. Keep the dashboard on loopback. Independent FIX client tests can use the standalone listener below.

## Standalone TCP profile

```sh
python -B -m edgedesk.trading.fix_gateway serve --port 9876
```

Connect only to `127.0.0.1:9876`. Stop the process with Ctrl+C. The server accepts up to eight concurrent connections. Each connection starts with an independent book and sequence 1 in each direction. Use printable ASCII values and the SOH byte `0x01` between fields. The header order is `8,9,35,49,56,34,52`. Use `8=FIX.4.4`, `49=EDGEDESK`, `56=PAPER` and UTC timestamps. The maximum BodyLength is 4,096 bytes. Tag 10 is the three-digit FIX checksum. The profile has no credentials or TLS and is intended only for local exercises.

| MsgType | Intent | Profile fields |
| --- | --- | --- |
| A | Logon | 98=0, 108 from 5 to 60 seconds, optional 141=Y or N |
| 0, 1, 5 | Heartbeat, test, logout | Test requests require 112, echoed by the heartbeat |
| D | New order | 11, 55, 54, 60, 38, 40, optional 44, required 59 |
| G | Cancel/replace | New-order fields plus 41 for the current client ID. Tag 38 includes prior fills. |
| F | Cancel | 41, new 11, 55, 54, 60 and total order quantity in 38 |
| H | Status | 11, 55 and 54 |
| 8, 9 | Execution report, cancel reject | Inspect 37, 11, 17, 150, 39, 14, 151, 6 and fill tags 32 and 31 where applicable |
| 3, j | Session and business rejects | Reason in 58 |
| U1, U2 | Edge Desk simulation extension | Send 11, 55, 54 and 38 to inject fictional external flow. U2 acknowledges the flow after any customer fills. |

Use unique client IDs of 1–32 letters, digits, underscores, dots or hyphens. Supported symbols are INFY, RELIANCE and TCS. Side 1 buys and 2 sells. Order type 1 is market and 2 is limit. Supply 44 only for a limit. Time in force 1 is GTC, 3 is IOC and 4 is FOK. Market orders require IOC or FOK.

This is a limited paper profile. Durable session recovery, gap-fill/resend, persistent duplicate detection across reconnects, standard market-data subscriptions and certification are outside phases 3L.1–3L.2. See the [FIX 4.4 repository](https://fixtrading.org/packages/fix-4-4-orchestra-repository/), [FIX session specification](https://www.fixtrading.org/wp-content/uploads/download-manager-files/FIX_Session_Layer_June_2020.pdf) and [QuickFIX 4.4 dictionary](https://github.com/quickfix/quickfix/blob/master/spec/FIX44.xml) for the wider standard.

## Verification

```sh
python -B -m unittest -v tests.python.test_fix_gateway
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_fix_api tests.python.test_team tests.python.test_project_structure
node tests/js/test_fix.cjs
```
