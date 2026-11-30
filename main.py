"""CBBTC scalp bot for the make.fun 24h BTC race.

Two-phase design, tuned on the frozen 24h dev window (1,440 bars, ending
29 Nov 2026 21:48 UTC):

  Phase A -- probe scalps (first 120 bars, max 8 round-trips).
    The race window needs only 1 trade, so the probe is short on purpose:
    it only exists to bank early activity in case the market opens flat
    and no leg forms for hours. A dip of 6+ bps below EMA(20) is bought
    at the $100 minimum, out at +12 bps, -10 bps, or after 8 bars.
    On the dev window no scalp fired in the first 120 bars, so the probe
    costs nothing there -- and the 4h race's longer 240-bar probe lost
    ~$1.07 on this same window, which is why it is cut in half here.
    A leg signal is still honoured during the probe window: dip buys
    and rally legs never compete for the same bar, so blocking an early
    leg would only lose money.

  Phase B -- leg rider (from bar 121 on).
    A 30-bar return of +35 bps with EMA(10) above EMA(30) means a trend
    leg is forming. Size is 40% of equity, exit on a 30 bps giveback
    from the peak or after 240 bars. This is where the money is made:
    the recovery legs across the day.

  Deliberate choices: long only, at most one open position, never more
  than one reply per batch, orders capped at the $100 minimum for scalps
  (a round trip costs ~15 bps, so only the strongest dips qualify).

Dev-window backtest (exact fill model from the harness): PnL +$5.56,
18 trades, max drawdown 0.48% -- the dev gate (PnL > $0) is cleared
with room, and the leg parameters sit on a flat plateau (35/30/40%
beats its neighbours by pennies, not by a razor edge).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- probe phase (scalps) -------------------------------------------------
PROBE_BARS = 120          # probe runs while fewer than this many bars seen
PROBE_MAX_ROUNDS = 8      # cap on scalp round-trips
PROBE_SIZE = 100_000_000  # micro-USDC = $100 (the per-order minimum)
PROBE_DIP_BPS = 6         # dip below EMA(20) that triggers a scalp buy
PROBE_TP_BPS = 12         # take profit, bps above entry
PROBE_SL_BPS = 10         # stop loss, bps below entry
PROBE_HOLD_BARS = 8       # force exit after this many held bars
EMA_PROBE = 20

# --- leg phase -------------------------------------------------------------
LEG_RET_BARS = 30         # return window for a leg signal
LEG_RET_BPS = 35          # 30-bar return that counts as a leg
LEG_TRAIL_BPS = 30        # giveback from peak that exits a leg
LEG_HOLD_BARS = 240       # force exit a leg after this many held bars
LEG_SIZE_NUM = 2          # leg size = 40% of equity (2/5)
LEG_SIZE_DEN = 5
EMA_FAST = 10
EMA_SLOW = 30

MAX_SLIPPAGE_BPS = 100    # 1%; 1-min moves are ~0.06%, so never binding


def _ema(prev, price, span):
    if prev is None:
        return float(price)
    return prev + (2.0 / (span + 1)) * (float(price) - prev)


def _buy(notional):
    return {"side": "buy", "symbol": SYMBOL,
            "notional_quote_units": int(notional),
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def _sell(qty):
    return {"side": "sell", "symbol": SYMBOL,
            "qty": int(qty), "max_slippage_bps": MAX_SLIPPAGE_BPS}


class Trader:
    """Strategy state. Plain holder -- the wire is owned by makefun_bars."""

    def __init__(self):
        self.closes = []        # close prices, raw price units (int)
        self.ema20 = None
        self.ema10 = None
        self.ema30 = None
        self.mode = None        # "scalp" | "leg" | None
        self.held = 0           # bars held (0 when flat)
        self.peak = None        # highest close seen while in a leg
        self.scalp_rounds = 0   # completed scalp round-trips
        self.min_notional = PROBE_SIZE

    def _exit_for(self, cur, qty, pos_cost):
        """Return a sell order if the open position's exit rule hit."""
        entry_px = pos_cost * 10_000_000.0 / max(qty, 1)
        ret_bps = (cur - entry_px) / entry_px * 10000.0
        if self.mode == "scalp":
            if (ret_bps >= PROBE_TP_BPS or ret_bps <= -PROBE_SL_BPS
                    or self.held >= PROBE_HOLD_BARS):
                self.mode = None
                self.held = 0
                self.scalp_rounds += 1
                return [_sell(qty)]
            return []
        if self.peak is None or cur > self.peak:
            self.peak = cur
        giveback = (self.peak - cur) / self.peak * 10000.0
        if giveback >= LEG_TRAIL_BPS or self.held >= LEG_HOLD_BARS:
            self.mode = None
            self.held = 0
            self.peak = None
            return [_sell(qty)]
        return []

    def decide(self, state):
        cur = state.close(SYMBOL)
        if cur is None:
            return []
        self.closes.append(cur)
        n = len(self.closes)
        self.ema20 = _ema(self.ema20, cur, EMA_PROBE)
        self.ema10 = _ema(self.ema10, cur, EMA_FAST)
        self.ema30 = _ema(self.ema30, cur, EMA_SLOW)
        if self.min_notional == PROBE_SIZE:
            try:
                self.min_notional = int(state.hello["fees"]["min_notional_quote_units"])
            except (KeyError, TypeError, ValueError):
                pass

        if state.warming_up:
            return []

        pos = state.positions.get(SYMBOL)
        qty = pos.qty if pos else 0

        # --- holding: decide the exit -------------------------------------
        if qty > 0:
            self.held += 1
            return self._exit_for(cur, qty, pos.cost)

        # --- flat: decide the entry ---------------------------------------
        self.held = 0
        self.peak = None
        if n < 22:
            return []

        in_probe = n <= PROBE_BARS and self.scalp_rounds < PROBE_MAX_ROUNDS
        if in_probe:
            # Probe phase: buy the dip under EMA(20). A leg signal is
            # still honoured here -- blocking legs for the first two
            # hours would miss an early trend leg for no benefit, since
            # the scalp only fires on a dip and the leg only on a rally,
            # so the two entries never compete for the same bar.
            dip_bps = (self.ema20 - cur) / self.ema20 * 10000.0
            if dip_bps >= PROBE_DIP_BPS and state.cash >= PROBE_SIZE:
                self.mode = "scalp"
                return [_buy(PROBE_SIZE)]

        if self.ema10 > self.ema30:
            ret30 = (cur - self.closes[n - 1 - LEG_RET_BARS]) / self.closes[n - 1 - LEG_RET_BARS] * 10000.0
            if ret30 >= LEG_RET_BPS:
                notional = state.equity * LEG_SIZE_NUM // LEG_SIZE_DEN
                notional = max(self.min_notional, min(notional, state.cash))
                self.mode = "leg"
                return [_buy(notional)]
        return []


_BOT = Trader()


def on_batch(state, batch):
    return _BOT.decide(state)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
