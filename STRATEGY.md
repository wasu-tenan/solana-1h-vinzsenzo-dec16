# Strategy notes and local variant comparison

All numbers below are **local/dev only**, from a home-grown simulator over the
kit's dev bars (136 hourly bars, 7 symbols) that mirrors the documented
harness economics: orders decided on bar k fill at bar k+1 open, 10 bps fee,
5 bps slippage, constant-product impact `1 + a/D1 (+ a/D2)` against pool
depth, 25% max weight, flatten at the final close. They are not official
scores, and the dev window is a single, mostly falling regime (equal-weight
buy-and-hold loses about $869 of the $10,000 there), so the goal was picking
the variant with the best risk-adjusted behaviour across windows, not the
best single-window PnL. Windows: full dev (136 bars), last 72 bars (the
final-window length, history before it used as warm-up), and nine overlapping
rolling 72-bar windows starting every 8 bars.

## Variants compared (final code, one change at a time)

| Variant | Dev 136 PnL | Trades | Max DD | Last-72 PnL | Rolling-72 median (min…max) |
|---|---|---|---|---|---|
| **Final: trend/washout blend, regime exposure** | **−257** | 43 | −4.0% | **−124** | **−116** (−266…+49) |
| Pure trend (washout weight 0) | −281 | 53 | −3.8% | −165 | −124 (−265…+16) |
| Pure washout (washout weight 1) | −293 | 55 | −4.1% | −156 | −154 (−284…−18) |
| Aggressive: always top-4, 2% band, 10% stop | −350 | 73 | −5.3% | −178 | −146 (−277…−48) |
| Defensive: top-3, strict score gate, 8% band | −522 | 30 | −5.1% | −99 | −34 (−300…+58) |
| Buy-and-hold, equal weight 7 symbols | −869 | 14 | — | −312 | −321 (−686…+382) |

The blend was the only variant that was near-best on every window at once:
pure trend buys strength just before hourly pullbacks, pure washout catches
falling knives, aggressive rotation pays its edge away in impact, and the
defensive variant's good last-72/rolling numbers come with the worst full-dev
result and the least upside participation if the forward window trends up
(which matters: a prize requires beating buy-and-hold).

## Revisions made from backtest evidence

1. **Anti-churn (biggest single gain).** The first draft re-ranked every bar
   and traded 167 times on dev for −770 PnL — costs, not direction, were the
   loss. Adding a 6-bar rebalance cadence, an incumbent score bonus, and a
   wider rebalance band cut trades to ~44 and roughly halved the loss.
2. **Trend/washout blend + separate regime signal.** Past 12–24h returns
   negatively predicted the next hour in dev, and pure washout beat pure
   trend on the full window but not the last 72. Blending 60/40 and driving
   exposure from the median *trend* score (so a washed-out market does not
   raise exposure into a continuing decline) improved every window.
3. **Parameter moderation.** A grid-tuned combo (3% band, 4% stop, −0.6 gate,
   80% exposure cap) scored better on dev (−264) but with 67 trades and
   parameters fitted to one falling window. The shipped values (5% band, 5%
   stop, −0.4 gate, 88% cap) are rounder midpoints; they scored −257 with
   43 trades and the shallowest drawdown of the aggressive family.

## Forward-window reasoning

The final is 72 hours, long-only, ranked by net PnL, with a prize only above
buy-and-hold and guardrails of ≥8 trades and ≤25% drawdown. The bot trades
well above the minimum (23–43 trades per 72 dev bars), keeps drawdown in
single digits on dev, stays mostly invested when the universe trends up
(needed to beat buy-and-hold in a rally), and retreats to cash in a broad
decline (where buy-and-hold bleeds). Known weakness: a choppy, directionless
72 hours will still bleed some fees, and a violent V-shaped reversal can
whipsaw the trailing stops.

## Kit grade-local result (dev, local only)

`node cli/makefun.mjs grade-local --kit . --bot ../repo --driver process`
(docker unavailable on this machine; process driver, Python 3.12 standing in
for 3.13 — the bot uses no version-specific features):

- net PnL **−256.65 USDC** (return −2.57%, 90% interval −358.49…−152.03)
- 39 trades over 7 symbols, win rate 0.286, **max drawdown 4.03%**,
  exposure 0.261, sharpe −0.092, 0 rejected orders
- fees 30.34 USDC; at 2x fees net PnL −286.62 USDC
- guardrails met (trades, symbols, drawdown); two executions reproduced
  byte for byte

That matches the home-grown simulator's −257 / 43 trades / −4.0% DD closely
enough to trust the variant comparisons above. Dev is a falling window where
equal-weight buy-and-hold loses ≈869, so −257 is a defensive result, not a
promise about the forward 72 hours.
