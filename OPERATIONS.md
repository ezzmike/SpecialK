# Operator guide

Use an account you control with no other writers. Keep your clock synchronized. Use a single host, one OS user and a consistent journal. Never share signing keys, account data, or journal files. Do not put keys in the project, CLI arguments, a pull request or a CI secret.

## Local journal permissions

On macOS and Linux, SpecialK creates `~/.specialk` with mode `0700`. Before opening the journal for a run or status command, it checks that the directory belongs to the current user and that its group and other permission bits are clear. If a directory you own has broader permissions, run `chmod 700 ~/.specialk` before retrying. On Windows, use your user profile's filesystem access controls to keep the directory private.

## Demo first

Create a [demo key](https://docs.kalshi.com/getting_started/demo_env) and store the unencrypted RSA PEM privately outside your checkout. Restrict file access to your OS user. Set the **key ID** and the **file path** in the terminal running SpecialK. No .env file is loaded.

```sh
export SPECIALK_DEMO_KEY_ID="your-demo-key-id"
export SPECIALK_DEMO_KEY_FILE="$HOME/.config/specialk/demo.pem"
```

PowerShell

```powershell
$env:SPECIALK_DEMO_KEY_ID = "your-demo-key-id"
$env:SPECIALK_DEMO_KEY_FILE = "$HOME\.config\specialk\demo.pem"
```

```sh
specialk check --mode demo
specialk run --mode demo --strategy paired --limit 35 --seconds 15
specialk status --mode demo --sync
```

At a window change, market discovery ignores closed rows returned by the open-market filter. It requires one active window and a complete page.

Demo availability and liquidity vary. If no matching two-sided market exists, wait. Never switch to live to bypass a demo failure.

## Real funds

Only proceed if you have verified the intended account, terms, fees, order lifecycle and recovery. Use separate production [API credentials](https://docs.kalshi.com/getting_started/api_keys) in `SPECIALK_LIVE_KEY_ID` and `SPECIALK_LIVE_KEY_FILE`. Run `specialk check --mode live` for signed reads only. A run uses the same flags as demo with `--mode live`. It requires typing the displayed mode and ticker in an interactive terminal. There is no unattended bypass.

The runner checks subaccount 0 on the current market's exchange for resting orders, unsettled positions and available principal. This is a point-in-time check. Fees can exceed the displayed principal cap. There is no account-wide lock, cumulative loss limit, automatic hedge, liquidation or replenishment. Market data uses REST snapshots. A three-second response-time guard cannot establish the exchange's source freshness.

## What happens on failure

- If Ctrl+C or a quote-read error interrupts a paper run, the journal marks its outstanding orders as `interrupted`. Fills already observed still count toward settlement when you run `specialk status --sync`.
- Signed orders are [expiring post-only limits](https://docs.kalshi.com/api-reference/orders/create-order-v2). NO purchases use the complementary YES ask. Two legs are sent sequentially. The first leg may fill even if the second fails.
- Ctrl+C during submission or the order wait requests cancellation of acknowledged orders. Cancellation can race a fill. Network or power loss may leave orders working until expiry. Confirm directly on Kalshi.
- A definite create rejection is journaled as `rejected`. A documented write-budget rejection or trading pause can therefore be reconciled even when the order never appears in order history. A duplicate or in-progress client order ID, a timeout, and a server error all require reconciliation before another entry. See [Kalshi order errors](https://docs.kalshi.com/getting_started/order_errors).
- On sync, a paper settlement missing from the live market endpoint is looked up by ticker in the public archive. Signed sync checks historical orders when a journaled submission is missing from the current order list. Missing or ambiguous matches leave the run unresolved. See [Kalshi historical data](https://docs.kalshi.com/getting_started/historical_data).
- A missing acknowledgement blocks further signed entries in that mode. Review open orders and fills on the exchange, then use `specialk status --mode demo --sync --json` with the correct mode. This queries orders and never resubmits. Multiple pages, missing IDs or inconsistent results fail closed. Preserve the journal and investigate any unresolved discrepancy. Do not delete it to clear the block.
- Signed status tracks order fills, including partial quantities. Display prices are limits. A closed run means order processing ended, not that positions have settled. Use the exchange for actual fees, inventory and final P&L.
- The local lock prevents simultaneous runs in the same mode and user directory. Offline status is unavailable while that mode is locked. A lost journal or another host can bypass local duplicate protection.

Status refreshes all outstanding runs in the selected mode, including runs older than the 20 shown in the terminal. Signed status with `--sync` only needs credentials when a run is outstanding. JSON output includes the full history. On the first open after upgrading, SQLite builds indexes for the existing history.
