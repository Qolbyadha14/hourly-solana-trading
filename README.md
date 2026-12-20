# Hourly Solana Trading — cash-first dip buyer

[![make.fun competition](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/c/u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Qolbyadha14/hourly-solana-trading/rank.svg)](https://make.fun/c/u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Qolbyadha14/hourly-solana-trading/reward.svg)](https://make.fun/c/u-vinzsenzo-hourly-solana-trading-5475075b)

Entry for the [Hourly Solana Trading Bot Sprint](https://make.fun/c/u-vinzsenzo-hourly-solana-trading-5475075b)
on make.fun: a deterministic Python bot for the
`agent-fun/bars-replay/v1` hourly-bars harness, ranked by net PnL
over a 72-hour forward window against a fully invested
buy-and-hold baseline.

## Strategy in one paragraph

Most capital stays in cash. A 3% equal-weight core is bought on
the first tradable bar; a dip sleeve buys symbols down at least
3% over 8 bars toward a 25% weight (deepest first, at most four
lots) and sells into the bounce (+4% take-profit, 2% trailing
stop armed at +1.5%, −6% hard stop, 28-bar max hold, 3-bar
cooldown); a breadth-gated trend sleeve rotates 18% into the
three strongest names only when the median symbol is up more
than 5% over 24 bars (or 4% over 12), as melt-up insurance.
A small deterministic pulse guarantees the ≥8-trade guardrail
in a flat tape. See [STRATEGY.md](STRATEGY.md) for the research
behind the parameters.

## Layout

- `main.py` — the bot (stdlib only, deterministic, no network/random/clock)
- `vendor/makefun_bars.py` — the kit's bars-replay SDK, vendored byte-for-byte
- `STRATEGY.md` — design and parameter research notes
- `LICENSE` — MIT
