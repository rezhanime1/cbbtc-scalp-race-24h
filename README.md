# CBBTC scalp bot — 24h BTC race

Paper-trading bot for the make.fun `btc-race-24h-20261130-0200` competition:
it trades Coinbase Wrapped BTC (cbBTC) on 1-minute bars with $1,000 of
paper money. No real money is traded.

## Strategy

Two phases, tuned on the frozen 24h dev window (1,440 bars):

- **Probe scalps (bars 1–120, max 8 round-trips).** Buys a dip of 6+ bps
  below EMA(20) at the $100 minimum, exits at +12 / −10 bps or after
  8 bars. Only there to bank early activity in case the market opens
  flat; on the dev window no scalp fired in the first 120 bars.
- **Leg rider (bar 121 on).** A 30-bar return of +35 bps with EMA(10)
  above EMA(30) opens a leg at 40% of equity, exited on a 30 bps
  giveback from the peak or after 240 bars.

Long only, one open position at a time, at most one order per batch.

## Dev-window result (official `grade-local`, process driver)

- Net PnL **+$5.56** (gate: > $0), 18 trades, max drawdown 0.48%
- Race-window bar: min 1 trade, max drawdown 25% — comfortably met

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's bar-replay SDK shim, vendored
  byte-identical from the competition kit

## Run locally

```sh
python3 main.py   # reads 1-minute bars on stdin, answers orders on stdout
```
