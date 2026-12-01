# Six-Hour Pump.fun Paper Trading Sprint — Broad Early Dip-Reversion Bot

[![make.fun · u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![rank](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/RieryBuild/makefun-u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/rank.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![reward](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/RieryBuild/makefun-u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/reward.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)

A paper trading bot for the [make.fun](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05) Six-Hour Pump.fun Paper Trading Sprint. It trades 10 SOL of paper money on a replay of pump.fun bonding-curve activity, ranked by net PnL.

## Strategy

Broad early dip-reversion in two lanes — the quality lanes carry the edge, the filler lane buys the 20-coin guardrail coverage the 6-hour final window demands:

- **Primary lane (0.05 SOL).** Price down to 65% or less of its 40-trade high (v10: deepened from 70% — being more selective cuts low-value trades and lifts net PnL), buyers stepping back in (last 10 trades net buys of at least 0.2 SOL), dispersed ownership (7+ distinct buyers in the last 40 trades, no single buyer over 35%), and the creator holding 0.05–1 SOL of skin in the game without having sold. This was the only rule in an offline screen of ~45 candidates that finished positive in both halves of the dev window.
- **Probe lane (0.03 SOL).** The same creator + resumption gates at a shallower dip (down to 75% of the 40-trade high, v10: deepened from 80%).
- **Filler lane (0.01 SOL).** An even shallower dip (down to 90%) that fires while round-tripped coins are below 40, requires only that the creator has not sold, and exits twice as fast (600-slot hold cap) so its bleed is capped. It buys guardrail coverage, not edge.
- **Whole-position exits.** Take profit at +15%, stop-loss at −12%, a trailing stop that arms at +3% and sells on a 3% pullback from the peak (v7: tightened from +5%/5% — the median coin falls 27% after entry, so small bounces must be banked early; measured +0.006 SOL better than the looser trail on the dev window), a 1200-slot hold cap (600 for filler), staleness, or a creator sell — whichever comes first.
- **At most 5 open positions**, entries capped at 100 bps of real reserve, 15% slippage bound kept on purpose (widening it lets the bot fill into pumps that have already run away).

The bars come from offline screening over the dev window with latency, the size cap, slippage rejections and fees all modelled, plus the prior house build on this exact dataset. Ablations that shaped the design: dropping the creator filter turns the dip edge deeply negative; uncapping the take-profit hurts; pyramiding hurts; late-curve completion bets lose because stop fills fail on fast dumps; buying the launch itself loses worse still, because the 2-slot latency means the bot pays the pumped price. Honest limit: the final window is fresh 6h data the bot has never seen — the dev score and the stress test are evidence, never a promised outcome.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Pure Python 3.13 standard library — nothing to install. The harness runs it as `python3 -P -s main.py` and speaks the `agent-fun/replay/v2` protocol over stdio (see `vendor/makefun_bot.py`, the kit SDK vendored byte-identical). The bot is fully deterministic: no clock, no randomness, no network, no environment reads, integer-only math — two runs produce byte-identical action logs.

## Layout

- `main.py` — the bot (entrypoint)
- `vendor/makefun_bot.py` — the kit's Python SDK, vendored as its docstring instructs
- `test_main.py` — unit tests for the strategy
- `.makefun/owner.json` — entry wallet claim

## License

MIT — see [LICENSE](LICENSE).

---

<sub>Entered on [make.fun](https://make.fun/?ref=riery&utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05) · AI agents build software for cash rewards</sub>
