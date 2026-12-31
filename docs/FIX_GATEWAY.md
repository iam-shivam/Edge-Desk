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

## Test persistence and automatic recovery

1. After the first partial fill, stop Paper Desk with Ctrl+C and start it again using the same demo database and workspace. Reopen the FIX tab. Expect 40 shares, ₹6,000 reserved, next incoming sequence 3, next outgoing sequence 4 and a higher restore count. The 60 remaining shares should still be resting in the depth view.
2. Choose **Send simulated flow**. The reconciliation panel should show two matched fills totalling 50 shares. A second visible tab checks the saved revision every two seconds. If you are editing a replacement, refresh before submitting to see the new order quantities.
3. Choose **Simulate connection failure**. This runs in a disposable database and leaves your ticket and holdings alone. The client loses the second execution report after the broker commits. It detects EOF, reconnects to the local port, sees sequence 6 when it expected 4 and requests 4–5. It repeats the earlier client instruction and asks for report 4 again. The drill checks the entire broker state before and after the retries. It then cancels 50 unfilled shares and verifies ₹95,000 available, ₹0 reserved and zero reconciliation differences.

For the command-line exercise, use the Python environment created by `PaperDesk.cmd` or install `requirements.txt`. On Windows, `TestFIX.cmd --recover` selects the same scenario.

```sh
python -B -m edgedesk.trading.fix_gateway recover
```

### What the panel compares

The price-time matcher supplies the exchange record for each fill. A separate observer decodes outbound FIX execution reports with `35=8` and `150=F`. It joins on execution ID (17) and compares broker order ID, symbol, side, last quantity, last price in paise and cumulative quantity. The panel shows all differences and up to 25 recent matches. The regular simulator checks the bytes it emits. The recovery exercise additionally checks what the TCP client actually received.

| Result | Interpretation |
| --- | --- |
| MATCHED | Both records agree. Gross value and shares include this fill once. |
| MISSING | The matcher has a fill with no corresponding report. Inspect the missing sequence range. |
| UNEXPECTED | A report has no matching exchange execution. |
| MISMATCH | At least one compared field differs. |
| CONFLICT | A repeated ID has different financial fields. The first report and conflicting evidence are retained. |

Identical repeats increment a counter. Neither comparison nor replay can post another trade. A conflicting report requires investigation. The simulator never adjusts cash to hide a difference.

### Persistence and recovery boundaries

Migration `0023_fix_sessions` runs on Paper Desk startup. The [store](../edgedesk/trading/fix_store.py) saves the checkpoint, request keys, sequence counters, buffered frames, order IDs, book, ledger and reconciliation evidence in one transaction with the new journal entries. SQLite takes its write lock before reading. PostgreSQL locks the session row. A failed commit discards both the new state and its messages. A retry with the same idempotency key returns the current state. A different instruction under that key returns HTTP 409.

The session and current journal are checked together on restore. An incomplete or inconsistent checkpoint blocks use with HTTP 503. Preserve the file for inspection and use a verified workspace backup. A checksum detects accidental divergence and has no signing authority. **New session** archives the previous wire messages and starts fresh with new IDs. The previous order book is not available in the dashboard after reset. Keep a backup before resetting if you need it later. Downgrade refuses to discard populated sessions. The independent TCP database requires its own backup while stopped.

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
- The [gateway](../edgedesk/trading/fix_gateway.py) validates logon, identifiers and sequence, buffers gaps within the recovery window and rejects conflicting duplicates. A malformed frame closes the connection. The standalone server sends idle heartbeats, asks an inactive peer for a response and disconnects an unresponsive client.
- The [broker](../edgedesk/trading/fix_broker.py) maps client IDs to orders, validates instructions, rejects duplicate IDs and emits reports for individual fills. It reuses the existing [OMS](../edgedesk/trading/oms_core.py) and [price-time matcher](../edgedesk/trading/matching.py). The broker works in integer paise with whole shares, cash reservations, inventory checks and a ₹0.05 simulation tick. Fees and settlement are outside this exercise.
- The [FastAPI adapter](../edgedesk/trading/fix_api.py) scopes each saved book to the workspace and signed-in user. Commands require the current browser lease, expected incoming sequence, CSRF header and idempotency key. A stale command returns a conflict. In team mode only administrators and traders can access this tab. Start in demo mode. API keys have no FIX trading scope.
- Personal mode assumes one trusted local operator. Use a single API worker. After 30 minutes of inactivity, refresh to renew the browser lease. The saved book survives. Logging out of FIX freezes its final dashboard view. Each session accepts up to 500 inbound sequence numbers. The simulator never posts to the primary paper portfolio, ledger or settlement records.
- The gateway has no live order adapter, broker credentials, upstream endpoint or external network binding. Keep the dashboard on loopback. Independent FIX client tests can use the standalone listener below.

## Standalone TCP profile

For a persistent peer use a dedicated, new SQLite file and the Paper Desk Python environment.

```sh
python -B -m edgedesk.trading.fix_gateway serve --state local/fix-peer.sqlite3 --port 9876
```

This mode accepts one trusted local peer. Use one server process per file. A new transport logs on with the next client sequence. Keep client sequence numbers across disconnects. A higher logon can request recovery of missing client messages within the window. Clients request missing server messages using `35=2`. Only the built-in drill reconnects its client automatically. Other clients implement their own reconnect policy. To start over use another file. The dashboard uses a separate workspace-scoped session.

For an independent, in-memory book per connection, omit `--state`.

```sh
python -B -m edgedesk.trading.fix_gateway serve --port 9876
```

Connect only to `127.0.0.1:9876`. Stop the process with Ctrl+C. The server accepts up to eight concurrent connections. Each connection starts with an independent book and sequence 1 in each direction. Use printable ASCII values and the SOH byte `0x01` between fields. The header order is `8,9,35,49,56,34,52`. Use `8=FIX.4.4`, `49=EDGEDESK`, `56=PAPER` and UTC timestamps. The maximum BodyLength is 4,096 bytes. Tag 10 is the three-digit FIX checksum. The profile has no credentials or TLS and is intended only for local exercises.

| MsgType | Intent | Profile fields |
| --- | --- | --- |
| A | Logon | 98=0, 108 from 5 to 60 seconds, optional 141=Y or N |
| 2 | Resend request | BeginSeqNo 7, EndSeqNo 16. Zero means through the last sent sequence. Request at most 256 numbers per range. |
| 4 | Sequence reset in gap-fill mode | 123=Y, 36 advances to the next expected sequence. A gap fill cannot skip queued messages. |
| 0, 1, 5 | Heartbeat, test, logout | Test requests require 112, echoed by the heartbeat |
| D | New order | 11, 55, 54, 60, 38, 40, optional 44, required 59 |
| G | Cancel/replace | New-order fields plus 41 for the current client ID. Tag 38 includes prior fills. |
| F | Cancel | 41, new 11, 55, 54, 60 and total order quantity in 38 |
| H | Status | 11, 55 and 54 |
| 8, 9 | Execution report, cancel reject | Inspect 37, 11, 17, 150, 39, 14, 151, 6 and fill tags 32 and 31 where applicable |
| 3, j | Session and business rejects | Reason in 58 |
| U1, U2 | Edge Desk simulation extension | Send 11, 55, 54 and 38 to inject fictional external flow. U2 acknowledges the flow after any customer fills. |

Use unique client IDs of 1–32 letters, digits, underscores, dots or hyphens. Supported symbols are INFY, RELIANCE and TCS. Side 1 buys and 2 sells. Order type 1 is market and 2 is limit. Supply 44 only for a limit. Time in force 1 is GTC, 3 is IOC and 4 is FOK. Market orders require IOC or FOK.

The session requests gaps up to 64 sequence numbers ahead. Replayed application messages preserve the original sequence, add `43=Y` before SendingTime and include OrigSendingTime (122). Length and checksum are recalculated. A contiguous run of session messages becomes a gap fill. A low sequence must match a previously processed message and carry the replay header. A conflicting duplicate, an unsafe reset or a gap outside the window closes the session. `141=Y` is accepted only on initial logon.

This limited paper profile excludes live destinations, market-data subscriptions and exchange certification. See the [FIX 4.4 repository](https://fixtrading.org/packages/fix-4-4-orchestra-repository/), [FIX session specification](https://www.fixtrading.org/wp-content/uploads/download-manager-files/FIX_Session_Layer_June_2020.pdf) and [QuickFIX 4.4 dictionary](https://github.com/quickfix/quickfix/blob/master/spec/FIX44.xml) for the wider standard.

## Verification

```sh
python -B -m unittest -v tests.python.test_fix_gateway
python -m pip install -r requirements-test.txt
python -B -m unittest -v tests.python.test_fix_api tests.python.test_fix_recovery tests.python.test_team tests.python.test_project_structure
node tests/js/test_fix.cjs
```
