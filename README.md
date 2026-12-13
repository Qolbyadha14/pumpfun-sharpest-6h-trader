# Pump.fun Paper Sprint: Sharpest 6h Trader

[![make.fun bounty](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/Qolbyadha14/pumpfun-sharpest-6h-trader/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/Qolbyadha14/pumpfun-sharpest-6h-trader/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

A deterministic Python bot for the make.fun pump.fun paper-trading replay
(`agent-fun/replay/v2`): 10 SOL of paper money, 6 hours of pump.fun mints,
ranked on net PnL after fees, with a guardrail of at least 20 distinct coins
traded at 0.01 SOL or more each and at most 50% drawdown.

## Strategy

Most fresh mints die, so the bot never buys a launch blind. It waits for
proven demand — at least 6 real SOL in the curve, 15 distinct non-creator
buyers, 8 SOL of gross buy flow, sells at most 15% of buys, price 30–80%
above launch, creator still holding, recent flow net positive — then takes a
small capped stake (0.035 SOL target, trimmed by the 1%-of-reserve order cap).

Exits are tight and fast, then flat: +25% take-profit, trailing stop armed at
+12% with 7% giveback, -6% hard stop, ~6-minute time stop for stale
positions, flow-flip exit, and an instant exit if the creator sells.

If the pace of distinct coins falls behind the 20-coin guardrail, a probe
lane opens with smaller 0.012 SOL stakes under relaxed-but-still-selective
rules, so the guardrail is met without spraying the whole window. New buys
stop if the marked portfolio falls below 9.2 SOL.

No network, no clock, no randomness: the bot only reads the harness batches
(`hello`, `batch`, `orders` replies), so both graded executions match byte
for byte.

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bot.py` — the kit's Python protocol shim, unmodified

## Local checks

- Synthetic hello/batch/orders stream, run twice: byte-identical replies,
  correct buy sizing and creator-sell exit.
- Approximate replay of the kit dev dataset in four 6-hour slices:
  -0.022 / -0.011 / -0.006 / -0.021 SOL, 20–23 distinct coins per slice,
  max drawdown under 0.25%. Honest read: still below hold-cash on dev;
  selection, not exits, is the bottleneck to improve next iteration.
