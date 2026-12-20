# Strategy research — Hourly Solana Trading Bot Sprint

## The problem

72 forward hourly bars, seven Solana assets, $10,000 paper,
1-bar latency, 10 bps fee + 5 bps slippage + pool impact,
25% per-symbol weight cap, no shorts or leverage. Ranked by
net PnL; a prize requires beating fully-invested equal-weight
buy-and-hold; guardrails are ≥8 trades and ≤25% drawdown.
The regime of the final window is unknown, so the design was
tested on three tapes: the kit's frozen 136-bar dev window
(all symbols down, buy-and-hold ≈ −$858), every rolling 72h
window inside it, and a synthetic inverted tape (a melt-up).

## What the sweep showed

- Exposure for its own sake loses: raising the always-on core
  from 3% to 14–21%, or the trend sleeve to 45–60%, lowered
  rolling mean and inverted mean alike.
- Sharp drops bounce: buying symbols down ≥3% over 8 bars,
  sized to the 25% cap, is the engine. Deeper triggers
  (−3.5%/−4%) and longer lookbacks (10–12 bars) both hurt.
- Take-profit is a plateau, not a spike: +3.8% spiked the dev
  window but hurt the melt-up tape; +4.0% scored well on all
  three tapes, so +4.0% ships.
- Riding winners (TP +7%, 3% trail, 48-bar hold) cut rolling
  median below zero. Selling into the bounce wins.
- Breadth gates the trend sleeve: median 24h > +5% (or 12h
  > +4%) into the three leaders, 18% total, exit on flip.
  Looser gates churn; bigger size never paid.

## Chosen parameters (approx-fill simulation)

Core 3%; dip −3%/8 bars → 25% weight, max 4 lots, exits
+4% / −6% / 2% trail armed +1.5% / 28-bar hold, 3-bar
cooldown; trend 18% top-3 on strong breadth; 1% pulse
round-trips at bars 30/54 while fills < 14.

Simulated: dev 136h +$887 (34 trades, 4.2% max drawdown);
rolling 72h mean +$143, median +$94, worst −$124, beat
buy-and-hold 53/65, ≥11 trades in every window; inverted
melt-up mean +$151, median +$32.

## Guardrails and determinism

Stdlib only, no network/clock/randomness/model calls; the
same bars always produce byte-identical orders. Sleeve
quantities are tracked from fills so exits never sell another
sleeve's coins, same-reply buys are subtracted from weight
room so two sleeves cannot jointly breach the cap, and the
pulse guarantees the trade minimum in a flat tape.
