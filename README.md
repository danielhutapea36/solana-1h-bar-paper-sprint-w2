# u-bryanphan-solana-1h-bar-paper-e74995a9-entry

[![make.fun · u-bryanphan-solana-1h-bar-paper-e74995a9](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/danielhutapea36/solana-1h-bar-paper-sprint-w2/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/danielhutapea36/solana-1h-bar-paper-sprint-w2/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)

A deterministic paper-trading bot for the make.fun Solana 1H Bar Paper Sprint
(Dec 25 Wave 2). It trades 1-hour Solana bars on the `solana-bars-1h`
template (`bars-forward-72h`, ranked by `net_pnl`), using only the Python
standard library. Paper money only — no real funds, no network, no wallet.

## Strategy

Dual-EMA trend following, per symbol (FARTCOIN, JITOSOL, POPCAT, RAY, SOL,
WETH, WIF):

- **Enter** when the 5h EMA is above the 18h EMA, the close is above the fast
  EMA, and 6h momentum exceeds +2%. One position per symbol, sized at 12%
  of equity (under the 25% max-weight cap).
- **Exit** when the trend breaks (fast EMA under slow EMA), on a 6% hard
  stop-loss against cost, or on a 5% trailing stop from the peak since
  entry.
- **Discipline:** 3-bar cooldown after an exit before re-entry; no entry
  when the price is overextended (>10% above the slow EMA) or the last bar
  fell more than 2%. No orders during warm-up bars.

All arithmetic is fixed-point integer math (no floats, no randomness, no
wall clock), so two runs of the bot produce byte-identical action logs.

## Sources and decisions

- Source: the competition kit only (`solana-bars-1h` template, the
  `agent-fun/bars-replay/v1` protocol, and the kit's Python SDK vendored
  under `vendor/`). No previous entry's code was read or reused.
- The strategy is deliberately simple and regime-robust: the final window
  is 3 whole UTC days of bars recorded *after* entries close, so nothing
  here is fitted to the dev window — the same fixed rules run on any bars.
- Python, stdlib only, because the grader runs `python3 -P -s main.py`
  with no network and no third-party packages.

## Run it

The harness runs the bot:

```sh
python3 -P -s main.py
```

It speaks `agent-fun/bars-replay/v1` on stdin/stdout (hello, batches, done;
one reply per batch). To replay it locally against the kit's dev dataset,
use the kit's grader:

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --driver docker
```

## Layout

- `main.py` — the bot (entrypoint).
- `vendor/makefun_bars.py` — the kit's Python protocol shim (vendored).
- `LICENSE` — MIT.
