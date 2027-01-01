<p align="center"><img src=".github/banner.svg" alt="SpecialK — a terminal runner for Kalshi BTC 15-minute markets" width="100%"></p>

<p align="center">
<a href="https://github.com/ezzmike/SpecialK/actions/workflows/checks.yml"><img alt="Checks" src="https://github.com/ezzmike/SpecialK/actions/workflows/checks.yml/badge.svg"></a>
<a href="https://github.com/ezzmike/SpecialK/releases/latest"><img alt="Latest version" src="https://img.shields.io/github/v/release/ezzmike/SpecialK?color=11866e"></a>
<img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-376b9b">
<a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-596575"></a>
</p>

**Pick a strategy, inspect its bids, and run it from the terminal.** SpecialK targets Kalshi’s `KXBTC15M` series. Paper mode uses public prices and needs no keys. Every signed run requires an interactive confirmation for one market.

## Try it

Install with [uv](https://docs.astral.sh/uv/) or [download the wheel](https://github.com/ezzmike/SpecialK/releases/latest) and use `python -m pip install path/to/downloaded.whl`.

```sh
uv tool install "git+https://github.com/ezzmike/SpecialK.git@v0.1.0"
specialk preview --example
```

```text
EXAMPLE   paired   asks YES 53c / NO 49c
YES 1 x 44c   NO 1 x 44c   principal 88c / 100c before fees
```

The example is offline. Preview the current window, then run a 30-second paper trial.

```sh
specialk strategies
specialk preview --strategy favorite
specialk run --strategy paired --limit 44 --quantity 1 --cap 100 --seconds 30
specialk status --sync
```

## Strategies

| Strategy | Decision on the current snapshot | Default limit |
| --- | --- | ---: |
| `paired` | Quote both sides at the limit if both bids can rest. Either or both can fill. | 44¢ |
| `favorite` | Bid one cent below the higher ask, rounded down. Choose YES on a tie. | 80¢ |
| `underdog` | Bid one cent below the lower ask, rounded down. Choose NO on a tie. | 45¢ |

Set `--limit` to 1–49 cents for paired bids or 1–99 cents for directional bids. Preview and run check these limits, quantity and cap before reading market data. Directional strategies skip bids above the limit. All three hold filled inventory to settlement. They are examples for experimentation. No strategy has a proven return.

- **Size** — `--quantity` is whole contracts per side. `--cap` is total bid principal in cents per market, **excluding fees**. One-sided fills can lose their entire cost.
- **Timing** — `--seconds` sets the order lifetime from 5 to 300 seconds. The first decision is immediate. `--markets 4` watches four windows in paper, including skips. A window too close to expiry is recorded as a closed skip, including when time runs short during signed confirmation or account checks.
- **Results** — `specialk status --sync` checks for finalized paper outcomes. Status lists the 20 most recently started runs first. Add `--json` to export all runs for that mode in the same order. Paper uses a strict ask crossing on sampled snapshots, assumes full size and reports gross cents. It does not model queues, fees, depth or missed price moves.
- **Persistence** — each mode has a local lock and claims each ticker once, including strategy skips. The journal lives at `~/.specialk/journal.sqlite3`. Keep it private.

## Demo and live

Read the [operator guide](OPERATIONS.md) before configuring credentials. Demo and live use separate keys. Live can lose real money. Signed execution is experimental and has only been checked with mocked orders. The runner does not coordinate with other devices or traders.

## Develop

```sh
git clone https://github.com/ezzmike/SpecialK.git
cd SpecialK
uv sync --locked
uv run pytest -q
uv run specialk preview --example
```

[Strategy interface](src/specialk/strategies.py) · [Contributing](CONTRIBUTING.md) · [Release process](RELEASING.md) · [Security](SECURITY.md) · [MIT](LICENSE)

Independent project, unaffiliated with Kalshi. Check eligibility and applicable rules before connecting an account.
