"""Deterministic paper-trading bot for make.fun `solana-bars-1h`
(`agent-fun/bars-replay/v1`, ranked by net_pnl over a 72h forward window).

Strategy: per-symbol dual-EMA trend following with momentum confirmation.
  - Fast EMA (5h) vs slow EMA (18h), both in fixed-point integer math so the
    run is byte-identical on every platform (no floats, no randomness, no
    clock, no network, no environment reads).
  - Enter long when fast EMA is above slow EMA, the close is above the fast
    EMA, and the 6h momentum is over +2%. One position per symbol, sized at
    12% of equity (under the 25% max-weight cap).
  - Exit when the trend breaks (fast EMA under slow EMA), the position
    loses 6% against its cost basis (hard stop-loss), or the close falls
    5% below the peak since entry (trailing stop).
    symbol rests for 3 bars before it can be re-entered, and entries are
    skipped when the price is overextended (>10% above the slow EMA) or
    the last bar fell more than 2% (no catching falling knives).
  - No orders during warm-up bars; sells always exit the full holding.

Stdlib only. Run by the harness as `python3 -P -s main.py`.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (all integer, deterministic) ---
FAST_SPAN = 5            # fast EMA span in bars
SLOW_SPAN = 18           # slow EMA span in bars
MOMENTUM_BARS = 6        # lookback for the momentum filter
MOMENTUM_MIN_BPS = 200   # require > +2% over MOMENTUM_BARS
POSITION_BPS = 1200      # 12% of equity per new position
STOP_LOSS_BPS = 600      # exit if position value falls 6% below cost
TRAIL_BPS = 500          # exit if close falls 5% below the peak since entry
COOLDOWN_BARS = 3        # bars to wait before re-entering a sold symbol
OVEREXT_BPS = 1000       # skip entry if close is >10% above the slow EMA
KNIFE_BPS = -200         # skip entry if the last 1h bar fell >2%
MAX_SLIPPAGE_BPS = 100   # 1% max slippage on every order
SCALE = 1_000_000        # fixed-point scale for EMA arithmetic


def _ema_alpha(span):
    """EMA smoothing factor 2 / (span + 1) as a fixed-point numerator."""
    return 2 * SCALE // (span + 1)


FAST_ALPHA = _ema_alpha(FAST_SPAN)
SLOW_ALPHA = _ema_alpha(SLOW_SPAN)


class SymbolState:
    """Per-symbol close history and EMA state (fixed-point ints)."""

    __slots__ = ("closes", "fast", "slow")

    def __init__(self):
        self.closes = []          # raw integer closes, oldest first
        self.fast = None          # fast EMA, fixed-point (price * SCALE)
        self.slow = None          # slow EMA, fixed-point (price * SCALE)

    def update(self, close):
        self.closes.append(close)
        if self.fast is None:
            self.fast = close * SCALE
            self.slow = close * SCALE
        else:
            self.fast = (FAST_ALPHA * close * SCALE
                         + (SCALE - FAST_ALPHA) * self.fast) // SCALE
            self.slow = (SLOW_ALPHA * close * SCALE
                         + (SCALE - SLOW_ALPHA) * self.slow) // SCALE

    def ready(self):
        return len(self.closes) > SLOW_SPAN

    def momentum_bps(self):
        """Return over the last MOMENTUM_BARS bars, in bps (int)."""
        if len(self.closes) <= MOMENTUM_BARS:
            return 0
        old = self.closes[-1 - MOMENTUM_BARS]
        if old <= 0:
            return 0
        return (self.closes[-1] - old) * 10000 // old

    def uptrend(self):
        """True when fast EMA > slow EMA and close > fast EMA."""
        if not self.ready():
            return False
        return self.fast > self.slow and self.closes[-1] * SCALE > self.fast

    def downtrend(self):
        """True when fast EMA < slow EMA."""
        if not self.ready():
            return False
        return self.fast < self.slow

    def overextended(self):
        """True when the close sits more than OVEREXT_BPS above the slow EMA."""
        if not self.ready():
            return False
        return self.closes[-1] * SCALE > self.slow * (10000 + OVEREXT_BPS) // 10000

    def last_bar_bps(self):
        """Return of the most recent 1h bar, in bps (int)."""
        if len(self.closes) < 2 or self.closes[-2] <= 0:
            return 0
        return (self.closes[-1] - self.closes[-2]) * 10000 // self.closes[-2]


class Bot:
    def __init__(self):
        self.symbols = {}
        self.peak = {}           # symbol -> highest close seen while holding
        self.last_sell_seq = {}  # symbol -> seq of the last exit (cooldown)

    def state_for(self, symbol):
        st = self.symbols.get(symbol)
        if st is None:
            st = SymbolState()
            self.symbols[symbol] = st
        return st

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            self.state_for(bar["symbol"]).update(int(bar["c"]))

        if state.warming_up:
            return []

        orders = []
        equity = state.equity
        if equity <= 0:
            return []

        # --- exits first: trend break, stop-loss, or trailing stop ---
        for symbol, holding in sorted(state.positions.items()):
            st = self.symbols.get(symbol)
            if st is None:
                continue
            close = state.close(symbol)
            if close is not None:
                peak = self.peak.get(symbol)
                self.peak[symbol] = close if peak is None else max(peak, close)
            value = state.value(symbol, holding.qty)
            stop_hit = holding.cost > 0 and value * 10000 < holding.cost * (10000 - STOP_LOSS_BPS)
            trail_hit = False
            if close is not None:
                peak = self.peak.get(symbol)
                if peak is not None and close * 10000 < peak * (10000 - TRAIL_BPS):
                    trail_hit = True
            if st.downtrend() or stop_hit or trail_hit:
                self.last_sell_seq[symbol] = state.seq
                self.peak.pop(symbol, None)
                orders.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": holding.qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })

        # --- entries: uptrend + momentum, one position per symbol ---
        sold = {o["symbol"] for o in orders if o["side"] == "sell"}
        for symbol in sorted(state.symbols):
            if symbol in state.positions and symbol not in sold:
                continue
            if symbol in sold:
                continue
            st = self.symbols.get(symbol)
            if st is None or not st.uptrend():
                continue
            if st.momentum_bps() <= MOMENTUM_MIN_BPS:
                continue
            if st.overextended():
                continue
            if st.last_bar_bps() < KNIFE_BPS:
                continue
            last_sell = self.last_sell_seq.get(symbol)
            if last_sell is not None and state.seq - last_sell <= COOLDOWN_BARS:
                continue
            if state.close(symbol) is None:
                continue
            room = state.weight_room(symbol)
            if room <= 0:
                continue
            notional = equity * POSITION_BPS // 10000
            notional = min(notional, room, state.cash)
            min_notional = int(state.hello["fees"]["min_notional_quote_units"])
            if notional < min_notional:
                continue
            orders.append({
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": notional,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })

        return orders


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
