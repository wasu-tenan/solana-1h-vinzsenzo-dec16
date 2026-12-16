# Solana 1H Bars Sprint — trend/washout rotation bot

[![make.fun · u-vinzsenzo-solana-1h-bars-sprint-7b8f6397](https://make.fun/badge/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397.svg)](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-solana-1h-bars-sprint-7b8f6397)
[![rank](https://make.fun/badge/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397/wasu-tenan/solana-1h-vinzsenzo-dec16/rank.svg)](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-solana-1h-bars-sprint-7b8f6397)
[![reward](https://make.fun/badge/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397/wasu-tenan/solana-1h-vinzsenzo-dec16/reward.svg)](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-solana-1h-bars-sprint-7b8f6397)

A deterministic, long-only trading bot for make.fun's hourly Solana OHLCV bars
replay harness (`agent-fun/bars-replay/v1`), built for the 72-hour forward
net-PnL window. Universe: FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF.
Capital 10,000 USDC, max 25% per symbol, no shorts, 10 bps fee + 5 bps
slippage + pool-depth price impact per trade.

## Strategy in brief

- **Selection score** per symbol: 60% volatility-normalised trend (6h/18h/42h
  log returns divided by hourly volatility) + 40% washout (24h fall, sign
  flipped) — prefers names trending up without being extended, or beaten
  down over a day and stabilising.
- **Regime exposure**: total invested fraction scales with the median trend
  score across the universe (10%–88% of equity). In a broad decline most of
  the account sits in cash, which is how it can finish ahead of buy-and-hold.
- **Anti-churn**: full re-ranking only every 6 bars, an incumbent score bonus
  for held names, and a 5%-of-equity rebalance band — hourly rotation mostly
  trades noise and pays impact for it (measured: see STRATEGY.md).
- **Risk cuts**: 5% trailing stop per position with a 6-bar cooldown,
  portfolio drawdown brakes at 8% (halve) and 12% (exit), volatility-tilted
  sizing, staged first entry, buy/sell slippage guards (120/250 bps).

## Layout

- `main.py` — the bot (Python 3.13, standard library only, deterministic).
- `vendor/makefun_bars.py` — the kit's Python shim, vendored byte-identical.
- `STRATEGY.md` — variant comparison on the kit dev data and design notes.
- `LICENSE` — MIT.

Local/dev numbers are in STRATEGY.md; they are not official scores. The final
score is net PnL on the 72-hour forward window after entries close.
