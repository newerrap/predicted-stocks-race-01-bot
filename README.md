[![make.fun · predicted-stocks-race-01](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![rank](https://make.fun/badge/predicted-stocks-race-01/newerrap/predicted-stocks-race-01-bot/rank.svg)](https://make.fun/bounty/predicted-stocks-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![reward](https://make.fun/badge/predicted-stocks-race-01/newerrap/predicted-stocks-race-01-bot/reward.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)

# predicted-stocks-race-01 bot

A paper-trading simulation bot for the [predicted.gg](https://predicted.gg) venue. It trades **no real money** — all orders are placed against a simulated/paper trading API for a trading-competition exercise.

## What it does

bot.py runs during the NYSE session (14:30-21:00 UTC) and periodically evaluates five symbols, ranks them by short-term trend strength, and places simulated market buy orders for the strongest one, subject to an overall exposure cap and a stop-loss rule. Outside the session it only logs heartbeats and places no orders.

main.py is a small utility that copies PREDICTED.json (read next to the script) to /output/PREDICTED.json (falling back to ./output/PREDICTED.json) and prints its handle field.

## Strategy summary

- **Market data**: 5-minute interval closes from the Yahoo Finance chart API for **SPY, QQQ, AAPL, NVDA, MSFT**.
- **Signal**: for each symbol, compute EMA12 and EMA26 over the closes. Trend score = (EMA12 - EMA26) / EMA26, plus a 30-minute momentum term (last close vs. the close 6 bars back). Symbols are ranked by this combined score.
- **Position sizing**: total long stock exposure is capped at **$4,000**, split into **12 tranches** of about $333 each. Buys are paced across the session (roughly one tranche unlocked every 1/12th of the session) and normally only placed when the top-ranked score is positive.
- **Stop-loss**: before any buy, every long stock position trading at or below **98% of its average cost** (a 2% drawdown) is sold in full.
- **Catch-up**: starting 2 hours before the close, if fewer than 10 stock fills have happened, the bot buys tranches of the strongest symbol (even with a non-positive score) until the projected fill count reaches 10, still respecting the exposure cap and tranche limit.
- **Cutoff**: no new buy orders are placed in the final 15 minutes of the session (after 20:45 UTC); stop-loss sells remain allowed until the close.

## How to run

```bash
# One-off file copy utility
python3 main.py

# Live-style run against predicted.gg (requires credentials)
export CT_API_KEY="..."
export RACE_COMMIT8="..."
python3 bot.py

# Dry-run / mock mode — no orders sent, no API key required
DRY_RUN=1 MOCK_PRICES=1 BOT_ONCE=1 python3 bot.py

# Built-in self-test
python3 bot.py --self-test
```

Environment variables:

| Variable | Purpose |
| --- | --- |
| `CT_API_KEY` | Bearer token for the predicted.gg API (required unless `DRY_RUN=1`) |
| `RACE_COMMIT8` | Sanitized into the `client_order_id` prefix (`mf1.<commit>.<counter>`); defaults to `localdev` |
| `DRY_RUN` | `1` disables all order placement (and, with no API key set, all live reads) and logs `DRY_RUN would ...` lines instead |
| `MOCK_PRICES` | `1` uses synthetic deterministic uptrending prices instead of calling Yahoo Finance |
| `BOT_ONCE` | `1` runs a single evaluation/heartbeat cycle and exits |
| `BOT_NOW_ISO` | Overrides the bot's notion of "now" (ISO-8601 UTC) for testing |
| `BOT_POLL_SECONDS` | Overrides the evaluation/heartbeat poll interval |
| `BOT_STATE_FILE` | Path to the persisted state file (default: `bot-state.json` next to `bot.py`) |

## Risk controls

- Hard **$4,000** total long stock exposure cap, checked before every buy (existing position value plus estimated value of open buy orders).
- Orders are sized in fixed **~$333 tranches** (1/12 of the cap), paced over the session rather than all at once.
- Automatic **stop-loss** exits any position down 2% or more from its average cost, checked before every buy decision.
- **No new buys in the final 15 minutes** of the session; only stop-loss sells remain active until close.
- The bot never buys with a negative/zero trend score outside the catch-up window.
- Every order carries a unique, idempotent `client_order_id` (persisted to disk before the order is sent), so a crash or restart can never double-submit the same order.
- A rejected fractional-quantity order is retried at most once, as a whole-share quantity, under a new order id — it is never retried indefinitely.
- All HTTP errors from the venue are logged and handled; a single failed request never crashes the evaluation loop.
- `DRY_RUN=1` guarantees no order is ever sent and no credentials are required, for safe testing.

SPDX-License-Identifier: MIT
