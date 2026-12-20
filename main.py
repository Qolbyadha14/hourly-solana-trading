"""Hourly Solana paper-trading bot for agent-fun/bars-replay/v1.

The final window is 72 forward hourly bars in an unknown regime,
ranked by net PnL, and a prize requires beating fully-invested
buy-and-hold. Research on the kit dev window, rolling 72h windows
and a synthetic inverted (melt-up) tape said the same thing three
ways: exposure for its own sake loses, sharp hourly drops bounce,
and breadth is the only reliable melt-up signal. So the bot is
cash-first and spends risk in three measured sleeves.

- Core (3%): equal-weight across the universe on the first
  tradable bar. Participation and guardrail trades, not the engine.
- Dip sleeve (the engine): buy symbols down at least 3% over the
  last 8 closes, deepest first, at most four lots, each sized
  toward 25% of equity and never past the harness weight cap.
  Exit at +4% take-profit, -6% stop, a 2% trailing stop armed
  once up 1.5%, or after 28 bars; 3-bar cooldown per symbol.
- Trend sleeve (insurance): only when universe breadth is strong
  (median 24h return above +5%, or median 12h above +4%) rotate
  18% of equity into the three 24h leaders, checked every 6 bars,
  and leave when breadth flips negative.
- Guardrail pulse: the minimum is 8 trades; if fills are still
  below 14 at bar 30 (again at 54), a 1% SOL round-trip keeps a
  flat tape safely above the minimum.

Deterministic and offline: stdlib only, no network, no clock, no
randomness, no model calls. Sleeve quantities are tracked from
fills, so one sleeve's exit never sells another sleeve's coins.
Signals use closes already seen; orders fill next bar (latency).
Parameters are plateau choices, not dev-window spikes: neighbours
of every constant scored within a few percent in the sweep.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

CORE_WEIGHT = 0.03
DIP_LOOKBACK = 8
DIP_DROP = 0.03
DIP_WEIGHT = 0.25
DIP_MAX_LOTS = 4
TAKE_PROFIT = 0.04
STOP_LOSS = 0.06
TRAIL = 0.02
TRAIL_ARM = 0.015
MAX_HOLD_BARS = 28
COOLDOWN_BARS = 3
TREND_WEIGHT = 0.18
TREND_MEDIAN_24H = 0.05
TREND_MEDIAN_12H = 0.04
PULSE_WEIGHT = 0.01
PULSE_MIN_FILLS = 14
BUY_SLIPPAGE_BPS = 600
SELL_SLIPPAGE_BPS = 800


class Lot:
    """One sleeve's holding in one symbol, tracked from fills."""

    __slots__ = ("qty", "cost", "entry_bar", "peak_close")

    def __init__(self, qty, cost, entry_bar, peak_close):
        self.qty = qty
        self.cost = cost  # quote units spent, fees included
        self.entry_bar = entry_bar
        self.peak_close = peak_close


class Bot:
    def __init__(self):
        self.history = {}          # symbol -> [close, ...] in arrival order
        self.lots = {}             # (sleeve, symbol) -> Lot
        self.pending = {}          # client_id -> (sleeve, symbol, side)
        self.core_pending = None   # symbols still owed a core buy
        self.cooldown_until = {}   # symbol -> first bar dip may re-enter
        self.filled_trades = 0
        self.pulse_open = False
        self.order_seq = 0

    def _client_id(self, sleeve, symbol):
        self.order_seq += 1
        return f"{sleeve}-{symbol.lower()}-{self.order_seq}"

    def _record_fills(self, batch):
        for fill in batch.get("fills", []):
            meta = self.pending.pop(fill["client_id"], None)
            if meta is None:
                continue
            sleeve, symbol, side = meta
            if fill["status"] != "filled":
                if sleeve == "pulse" and side == "buy":
                    self.pulse_open = False
                continue
            if sleeve == "core" and self.core_pending is not None:
                self.core_pending.discard(symbol)
            qty = int(fill["qty"])
            notional = int(fill["notional_quote_units"])
            fee = int(fill["fee_quote_units"])
            self.filled_trades += 1
            key = (sleeve, symbol)
            if side == "buy":
                lot = self.lots.get(key)
                if lot is None:
                    seen = self.history.get(symbol)
                    close = seen[-1] if seen else int(fill["price"])
                    self.lots[key] = Lot(qty, notional + fee,
                                         fill["fill_bar"], close)
                else:
                    lot.qty += qty
                    lot.cost += notional + fee
            else:
                lot = self.lots.get(key)
                if lot is not None and lot.qty > 0:
                    sold = min(qty, lot.qty)
                    lot.cost = lot.cost * (lot.qty - sold) // lot.qty
                    lot.qty -= sold
                    if lot.qty <= 0:
                        del self.lots[key]
                if sleeve == "pulse":
                    self.pulse_open = False

    def _ret(self, symbol, lookback):
        closes = self.history.get(symbol, [])
        if len(closes) <= lookback or closes[-1 - lookback] <= 0:
            return None
        return closes[-1] / closes[-1 - lookback] - 1.0

    def _median_return(self, symbols, lookback):
        values = [r for r in (self._ret(s, lookback) for s in symbols)
                  if r is not None]
        return statistics.median(values) if values else None

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            self.history.setdefault(bar["symbol"], []).append(int(bar["c"]))
        self._record_fills(batch)
        if state.warming_up:
            return []
        rel = state.seq - state.warmup_bars
        symbols = sorted(state.symbols)
        equity = state.equity
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        orders = []
        cash_left = state.cash
        ordered_buy = {}  # symbol -> quote units ordered in this reply

        def buy(sleeve, symbol, budget):
            nonlocal cash_left
            # weight_room sees settled positions only, so subtract
            # buys already ordered in this reply or two sleeves
            # could jointly breach the per-symbol weight cap.
            room = state.weight_room(symbol) - ordered_buy.get(symbol, 0)
            amount = int(min(budget, room * 0.97, cash_left))
            if amount < min_notional or state.close(symbol) is None:
                return False
            cid = self._client_id(sleeve, symbol)
            orders.append({"side": "buy", "client_id": cid,
                           "symbol": symbol,
                           "notional_quote_units": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            self.pending[cid] = (sleeve, symbol, "buy")
            cash_left -= amount
            ordered_buy[symbol] = ordered_buy.get(symbol, 0) + amount
            return True

        def sell(sleeve, symbol, qty):
            held = state.positions.get(symbol)
            if held is None or qty <= 0:
                return False
            qty = min(qty, held.qty)
            if qty <= 0:
                return False
            cid = self._client_id(sleeve, symbol)
            orders.append({"side": "sell", "client_id": cid,
                           "symbol": symbol, "qty": qty,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            self.pending[cid] = (sleeve, symbol, "sell")
            return True

        # Core: one equal-weight pass, retried per symbol until
        # filled or in flight, so a missing first bar cannot skip it.
        if self.core_pending is None:
            self.core_pending = set(symbols)
        if self.core_pending:
            per_symbol = CORE_WEIGHT * equity / max(1, len(symbols))
            in_flight = {symbol for (sleeve, symbol, side)
                         in self.pending.values()
                         if sleeve == "core" and side == "buy"}
            for symbol in sorted(self.core_pending):
                if symbol not in in_flight and state.close(symbol) is not None:
                    buy("core", symbol, per_symbol)
            if orders:
                return orders

        exiting = set()
        median_24h = self._median_return(symbols, 24)

        # Exits first: profit, stop, trail, age, or breadth flip.
        for (sleeve, symbol), lot in sorted(self.lots.items()):
            if sleeve == "core":
                continue
            close = state.close(symbol)
            if close is None or lot.cost <= 0:
                continue
            lot.peak_close = max(lot.peak_close, close)
            gain = state.value(symbol, lot.qty) / lot.cost - 1.0
            peak_gain = (state.value(symbol, lot.qty, lot.peak_close)
                         / lot.cost - 1.0)
            age = rel - (lot.entry_bar - state.warmup_bars)
            reason = (
                gain >= TAKE_PROFIT
                or gain <= -STOP_LOSS
                or (peak_gain >= TRAIL_ARM
                    and close <= lot.peak_close * (1.0 - TRAIL))
                or age >= MAX_HOLD_BARS
                or (sleeve == "trend" and median_24h is not None
                    and median_24h < 0)
            )
            if reason and sell(sleeve, symbol, lot.qty):
                exiting.add(symbol)
                if sleeve == "dip":
                    self.cooldown_until[symbol] = rel + COOLDOWN_BARS

        # Dip entries: deepest 8-bar drops first, capped lot count.
        dip_lots = sum(1 for (sleeve, _) in self.lots if sleeve == "dip")
        dip_pending = sum(1 for (sleeve, _, side) in self.pending.values()
                          if sleeve == "dip" and side == "buy")
        candidates = []
        for symbol in symbols:
            if symbol in exiting or ("dip", symbol) in self.lots:
                continue
            if rel < self.cooldown_until.get(symbol, 0):
                continue
            drop = self._ret(symbol, DIP_LOOKBACK)
            if drop is not None and drop <= -DIP_DROP:
                candidates.append((drop, symbol))
        candidates.sort()
        for _, symbol in candidates[:max(0, DIP_MAX_LOTS - dip_lots
                                         - dip_pending)]:
            buy("dip", symbol, DIP_WEIGHT * equity)

        # Trend insurance: strong breadth only, checked every 6 bars.
        trend_open = any(sleeve == "trend" for (sleeve, _) in self.lots)
        trend_pending = any(sleeve == "trend" and side == "buy"
                            for (sleeve, _, side) in self.pending.values())
        if rel >= 24 and rel % 6 == 0 and not trend_open and not trend_pending:
            median_12h = self._median_return(symbols, 12)
            strong = ((median_24h is not None
                       and median_24h > TREND_MEDIAN_24H)
                      or (median_12h is not None
                          and median_12h > TREND_MEDIAN_12H))
            if strong:
                ranked = sorted(
                    symbols,
                    key=lambda s: (-(self._ret(s, 24) or -9.0), s))
                for symbol in ranked[:3]:
                    if symbol not in exiting and ("trend", symbol) not in self.lots:
                        buy("trend", symbol, TREND_WEIGHT * equity / 3.0)

        # Guardrail pulse: core alone is 7 fills, one short of the
        # 8-trade minimum. Scheduled 1% round-trips (open at bar
        # 30/54, close 6 bars later) only fire while fills are scarce.
        pulse_symbol = ("SOL" if "SOL" in state.symbols
                        else (symbols[0] if symbols else None))
        if pulse_symbol is not None and self.filled_trades < PULSE_MIN_FILLS:
            if rel in (30, 54) and not self.pulse_open:
                if buy("pulse", pulse_symbol, PULSE_WEIGHT * equity):
                    self.pulse_open = True
            elif rel in (36, 60):
                lot = self.lots.get(("pulse", pulse_symbol))
                if lot is not None:
                    sell("pulse", pulse_symbol, lot.qty)

        return orders


def main():
    makefun_bars.run(Bot().on_batch)


if __name__ == "__main__":
    main()
