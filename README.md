# Late-Curve Limit Momentum

[![Competition](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5.svg)](https://make.fun/c/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![Rank](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/bbulls013/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/rank.svg)](https://make.fun/c/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![Reward](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/bbulls013/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/reward.svg)](https://make.fun/c/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)

A deterministic Python bot for the make.fun pump.fun replay template
(`agent-fun/replay/v2`), built for the six-hour paper-trading sprint.

## Strategy

Backtesting on the kit's dev window showed that chasing fresh curves is a
losing game after the two-slot latency and the roughly 1.25%-per-side fee
load: fills land at the top of the spike that triggered them. The coins
that held up were late-stage curves — real reserves already in the tens of
SOL, broad recent buying, still short of completion — traded small and
cut fast.

- **Entry:** real reserves between 45 and 75 SOL, at least 10 distinct
  buyers and 30 trades in the last ~60 seconds, buy volume ahead of sell
  volume. One position per coin, ever.
- **Execution:** buys carry a tight 3% slippage guard, so a fill that
  would land far above the decision price is rejected for free and the
  signal is simply re-sent while it lives — a poor man's limit order.
  Clip is 0.10 SOL, subject to the 1%-of-real-reserves size cap.
- **Exit:** −6% stop, +70% take-profit, a trailing stop that arms at
  +15% and gives back 26% from the peak, a 10-minute stall exit, and a
  hard 12-minute rotation cap.
- **Guardrail pace:** if distinct round-tripped coins fall behind the
  pace needed for the 20-coin minimum, the entry bar relaxes to any
  liquid curve with live buy flow.

## Layout

- `main.py` — the strategy (standard library only).
- `vendor/makefun_bot.py` — the kit's Python protocol shim, unmodified.

Run it the way the grader does: `PYTHONHASHSEED=0 python3 -P -s main.py`,
speaking newline-delimited JSON on stdin/stdout.
