# Edge Desk on Windows

Extract the full project to a private, trusted folder outside cloud sync. Keep the folder in place while sign-in launch is enabled. Use the same Windows account for setup and normal use. Python 3.11 or newer should be available as `python.exe` on PATH.

## Set up the scanner

Double-click **Configure.cmd**. Choose **1**, then **1** again for Public. This runs personal NSE bots without a Kite login or an NSE API key. Saving again replaces previous choices and credentials. Existing Kite-only configurations keep their prior behavior until you opt in to bots.

| Source | Prerequisite | Available messaging |
| --- | --- | --- |
| Public | Internet access. Prices may be delayed. | NSE questions and scheduled NSE updates |
| Monetry | Run your local terminal on port 8810. The chart API uses Yahoo data. | Same NSE bot options |
| Kite | Install the [official CLI](https://github.com/zerodha/kite-cli/blob/main/docs/INSTALL.md), then run `kite auth login` privately. Renew the session when required. | Same NSE bot options plus separate intraday Kite alerts |

All messaging is off by default. After setup, reopen **Configure.cmd** and choose **2** to start the app in a console, or use **Start.cmd**. Keep the console open. Stop a manual run with Ctrl+C.

## Private questions and automatic updates

1. Type **YES** for private questions on Telegram, WhatsApp or both. Only use your own private chat and phone number.
2. Choose separately for each bot whether to receive scheduled updates. Type **YES** to request delayed market summaries at **09:35, 12:30 and 15:20 IST** and end-of-day research signals at **18:15 IST** on eligible days. Data availability affects delivery. The research signals do not execute trades.
3. Enter the requested fields at the hidden prompts. Kite users can select intraday broker alerts independently. You can decline Monetry startup for public mode.
4. Start the app and message the bot privately. Try `RELIANCE 5 saal ka trend aur volume` or `Aaj top movers kaun hain?`. Setup itself sends nothing. A running worker can send real messages and incur provider fees.
5. **Send /subscribe in each private chat to start scheduled delivery.** Both the Windows preference and this chat opt-in are necessary. Send /status to check, STOP to pause NSE reports or /subscribe to resume. These commands control the NSE scheduler. If you separately enabled legacy Kite signals, disable those in Configure.cmd. Twilio may also apply a provider-level opt-out. Follow its re-subscription instructions before resuming.

## Preview and commands

Run BotPreview.cmd or open Private bots in the running dashboard. Preview uses public NSE data and does not send, subscribe, or modify your accounts. The exported Snapshot.html has four saved examples. You can also run `python -X utf8 -B -m edgedesk.integrations.private_bots "/calls"`.

| Private question | Result |
| --- | --- |
| /help | Supported English and Hinglish patterns |
| /stock INFY 3m | Last published daily price, trend, volume and action details |
| 5 saal ka RELIANCE trend aur bonus dikhao | Raw history with corporate actions, subject to message size |
| Aaj market kaisa hai? | Delayed NSE cash-market gainers and losers |
| /calls | Six-symbol end-of-day breakout check, including no-signal outcomes |

The scanner compares a completed close against the prior 20 session highs and lows and requires at least 1.5 times the median volume. It excludes detected missing dates and corporate action windows. It uses observed watchlist sessions, so shared gaps may resemble holidays. On-demand reports can show an earlier date. The morning, midday and afternoon scheduler accepts same-day mover snapshots at most 20 minutes old. It retries missing data within 10 minutes of each slot. The 18:15 scan waits for same-day EOD prices, allowing partial coverage after 18:45 and ending before 19:15. No weekend deliveries or catch-up blasts. These are educational price observations. Neither broker messages nor orders are triggered by them.

## Operation and privacy

Telegram uses long polling. WhatsApp checks the newest 50 Twilio records for your sender and recipient approximately every 30 seconds. Use a dedicated pair with inbound message retention. Only private messages matching that owner are eligible. Ordinary questions more than ten minutes old are ignored. A sender can stop scheduled NSE updates with STOP. Direct answers use the open [WhatsApp customer-service window](https://www.twilio.com/docs/whatsapp/api). Scheduled reports always use the approved one-variable template. Example template wording is “Your requested Edge Desk market report is {{1}}. Reply STOP to pause.” Check provider approval for your use case. Never send passwords, trading credentials or broker instructions. Twilio and Telegram can retain messages in their systems.

The app stores the last Telegram offset, per-channel opt-in and attempted delivery state in local/private_bots.sqlite3. It does not store chat text there. The Private bots tab reports provider polling and the most recent submission attempt. Accepted means the provider accepted the submission, which does not confirm handset delivery. Unconfirmed attempts are not retried automatically to avoid duplicates. Keep local/ private and run one instance only.

For an equivalent foreground launch with credentials already present in the process environment, run `python -B terminal.py --source public --bots telegram whatsapp --updates telegram whatsapp`. Omit --updates for questions only or remove an unused channel in both places.

Use a dedicated Telegram bot with no active webhook or other poller. Only one worker should consume [Telegram updates](https://core.telegram.org/bots/api#getupdates). For WhatsApp the worker reads the [Twilio message log](https://www.twilio.com/docs/messaging/api/message-resource) for the configured number pair. Ensure that inbound message bodies are available and turn off any competing automatic reply on that sender. The worker does not need a public inbound server. Responses can take a polling interval plus the NSE retrieval time.

| Field | What to enter |
| --- | --- |
| TG_TOKEN | Private token for your bot from Telegram's @BotFather |
| TG_CHAT | Your own positive numeric private chat ID. Send the bot a message first and obtain the ID privately from [getUpdates](https://core.telegram.org/bots/api#getupdates) before starting the worker. |
| TW_SID and TW_TOKEN | Twilio account SID beginning with AC and account auth token |
| WA_FROM and WA_TO | Twilio WhatsApp sender and your own opted-in recipient, respectively. Enter distinct numbers in international format beginning with +. Omit the whatsapp prefix. |
| WA_TEMPLATE | Required for scheduled WhatsApp messages or intraday Kite alerts only. Use an [approved Twilio template](https://www.twilio.com/docs/whatsapp/tutorial/send-whatsapp-notification-messages-templates) content SID beginning with HX and one text variable `{{1}}`. Direct answers use the user-initiated conversation window. Verify that your use is allowed by the provider. |

The wizard stores the source and selected field names in `local/private.xml`. It saves all field values as [Windows DPAPI-protected secure strings](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/export-clixml?view=powershell-5.1). They are tied to the current Windows account and machine. Programs running under this account can recover the secrets. The scanner receives them in its process environment while running. Keep the entire `local` directory out of source control, archives and shared folders.

To turn messaging off, stop any running instance, repeat setup and decline both bots and all Kite alerts. Restart the scanner. To forget all preferences, stop the app and remove `local/private.xml`. Revoke any exposed credentials directly with the provider.

## Optional Windows sign-in launch

Choose **3** only if you want this server to start automatically using your saved settings. This registers an [interactive, limited-privilege task](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskprincipal) named `EdgeDesk-<your Windows SID>`. The task starts hidden on the next sign-in. It stores no Windows password. The computer must be awake, online and signed in. Broker authentication is only needed for the associated broker features.

Avoid starting a second copy manually. Check the task state and last result in Task Scheduler. Choose **4** to stop and unregister this task before moving the project or changing the active configuration. This keeps stored preferences. Stop any separate manual run with Ctrl+C. Re-enable startup after checking changes.

If Windows blocks scripts or task registration, follow the policy for your machine. You can still launch the public scanner from the repository root with `python -B terminal.py --source public`.

### Equivalent PowerShell commands

Choose only the desired action.

| Action | Command |
| --- | --- |
| Save preferences | `powershell.exe -NoProfile -File .\Automation.ps1 -Configure` |
| Run in foreground | `powershell.exe -NoProfile -File .\Automation.ps1 -Run` |
| Register on sign-in | `powershell.exe -NoProfile -File .\Automation.ps1 -Enable` |
| Stop and remove the sign-in task | `powershell.exe -NoProfile -File .\Automation.ps1 -Disable` |
