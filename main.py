"""Solana 1H bars bot: volatility-normalised multi-horizon momentum rotation.

Idea, in one paragraph: over a 72-hour forward window the only durable edge a
long-only hourly bot can plausibly harvest is trend persistence, and the main
ways to give it back are (a) staying fully invested through a broad decline,
(b) churning positions and paying fee + slippage + pool impact every hour,
and (c) concentrating in the shallowest, wildest symbol.  So this bot scores
every symbol by its 6h/18h/42h log returns divided by its own hourly
volatility, holds only the strongest few, scales total exposure by how broad
the uptrend is across the whole universe, rebalances only when the target has
moved materially (hysteresis), sizes down high-volatility names, and cuts any
position that falls far from its peak since entry.  Cash is a position: in a
broad downtrend most of the account sits in USDC, which is also how it can
finish ahead of a buy-and-hold baseline that rides the decline down.

Everything is deterministic: no clock, no environment, no randomness.  Prices
are only ever used as ratios, so the harness's integer price scales cancel.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402  (vendored kit shim, byte-identical to the kit)

# --- strategy constants (few, round, chosen for robustness, not fitted) ---
HORIZONS = ((6, 0.20), (18, 0.40), (42, 0.40))  # (hours, weight) trend legs
REVERSAL_WEIGHT = 0.40     # selection score: (1-w)*trend + w*washout(24h)
REVERSAL_HOURS = 24
MAX_NAMES = 4              # hold at most this many symbols at once
MAX_WEIGHT = 0.24          # per-symbol cap, a buffer under the harness 25%
MAX_EXPOSURE = 0.88        # never target 100%: rotation buys need cash on hand
MIN_SCORE = -0.40          # a symbol must not be in a clear downtrend to be held
REBALANCE_BAND = 0.05      # ignore target changes smaller than 5% of equity
EXIT_BAND = 0.03           # ...but always complete an exit above 3% of equity
TRAILING_STOP = 0.05       # cut a position 5% below its peak close since entry
STOP_COOLDOWN = 6
REBALANCE_EVERY = 6        # full re-ranking only every 6 bars (stops any bar)
INCUMBENT_BONUS = 0.35     # score bonus for a held symbol: stickiness vs churn          # bars a stopped-out symbol stays unbuyable
DD_HALVE = 0.08            # portfolio drawdown that halves target exposure
DD_EXIT = 0.12             # portfolio drawdown that exits everything
BUY_SLIPPAGE_BPS = 120     # do not chase a buy that has already run away
SELL_SLIPPAGE_BPS = 250    # exits should execute even in a fast fall
MIN_NOTIONAL = 1_000_000   # harness minimum order, quote units (1 USDC)


def clamp(value, low, high):
    return low if value < low else high if value > high else value


class Strategy:
    """Stateful target-weight calculator, fed one close per symbol per bar."""

    def __init__(self):
        self.closes = {}        # symbol -> [close, ...] oldest first
        self.bar = -1           # bars seen so far (tradable or warm-up)
        self.peak_equity = None
        self.entry_peak = {}    # symbol -> highest close since position opened
        self.held_since = {}    # symbol -> bar the position first appeared
        self.cooldown_until = {}  # symbol -> first bar it may be bought again
        self.first_trade_bar = None
        self.trades_seen = 0
        self.cached_targets = None
        self.last_rebalance_bar = None

    # -- market data -----------------------------------------------------
    def observe(self, symbol, close):
        self.closes.setdefault(symbol, []).append(float(close))

    def hourly_vol(self, symbol):
        """Std-dev of the last up-to-48 hourly log returns, floored/capped."""
        closes = self.closes.get(symbol, [])
        rets = [math.log(closes[i] / closes[i - 1])
                for i in range(max(1, len(closes) - 48), len(closes))]
        if len(rets) < 3:
            return 0.005
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return clamp(math.sqrt(var), 0.002, 0.015)

    def trend_score(self, symbol):
        """Volatility-normalised blended momentum; None without enough data.

        Each horizon contributes return / (vol * sqrt(hours)), a t-statistic
        like quantity, so a quiet asset drifting up steadily can outrank a
        wild asset that jumped once.  Short histories (no warm-up) simply
        use whichever horizons are available.
        """
        closes = self.closes.get(symbol, [])
        if len(closes) < 4:
            return None
        vol = self.hourly_vol(symbol)
        total, weight_used = 0.0, 0.0
        for hours, weight in HORIZONS:
            if len(closes) > hours:
                ret = math.log(closes[-1] / closes[-1 - hours])
                total += weight * ret / (vol * math.sqrt(hours))
                weight_used += weight
        if weight_used == 0:  # 4..6 bars: use the whole history as one leg
            hours = len(closes) - 1
            ret = math.log(closes[-1] / closes[0])
            return ret / (vol * math.sqrt(hours))
        return total / weight_used

    def score(self, symbol):
        """Selection score: mostly trend, partly washout.

        Pure trend kept buying strength just before hourly pullbacks and pure
        washout kept catching falling knives in the dev window; the blend
        prefers a name that is trending up without being extended, or one
        that has fallen hard over a day and started to stabilise.  The
        washout leg is the 24h return with its sign flipped, normalised the
        same way as the trend legs.
        """
        trend = self.trend_score(symbol)
        if trend is None:
            return None
        closes = self.closes[symbol]
        if len(closes) <= REVERSAL_HOURS:
            return trend
        vol = self.hourly_vol(symbol)
        washout = -math.log(closes[-1] / closes[-1 - REVERSAL_HOURS]) / (
            vol * math.sqrt(REVERSAL_HOURS))
        return (1 - REVERSAL_WEIGHT) * trend + REVERSAL_WEIGHT * washout

    # -- position bookkeeping --------------------------------------------
    def note_positions(self, held):
        """Track entry peaks for trailing stops; forget closed positions."""
        for symbol in list(self.entry_peak):
            if symbol not in held:
                del self.entry_peak[symbol]
                self.held_since.pop(symbol, None)
        for symbol in held:
            close = self.closes[symbol][-1]
            if symbol not in self.entry_peak:
                self.entry_peak[symbol] = close
                self.held_since[symbol] = self.bar
            else:
                self.entry_peak[symbol] = max(self.entry_peak[symbol], close)

    # -- the decision ------------------------------------------------------
    def target_weights(self, equity, held):
        """Desired weight per symbol (fraction of equity); rest stays cash."""
        self.note_positions(held)
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0

        scores = {}
        for symbol in self.closes:
            value = self.score(symbol)
            if value is not None:
                scores[symbol] = value
        if not scores:
            return {}

        # Trailing stops override the score ranking.
        stopped = set()
        for symbol in held:
            peak = self.entry_peak.get(symbol)
            age = self.bar - self.held_since.get(symbol, self.bar)
            if peak and age >= 3 and self.closes[symbol][-1] < peak * (1 - TRAILING_STOP):
                stopped.add(symbol)
                self.cooldown_until[symbol] = self.bar + STOP_COOLDOWN

        # Between rebalances, keep the previous targets (stops still apply):
        # hourly re-ranking mostly trades noise and pays impact for it.
        staging_done = (self.first_trade_bar is not None
                        and self.bar - self.first_trade_bar == 4)
        if (self.cached_targets is not None and not stopped and not staging_done
                and drawdown <= DD_EXIT
                and self.bar - self.last_rebalance_bar < REBALANCE_EVERY):
            return {s: w for s, w in self.cached_targets.items() if s not in stopped}

        # Regime: the median *trend* score says whether the whole universe
        # trends up (kept separate from selection, so a washed-out market
        # does not by itself raise exposure into a continuing decline).
        ranked = sorted(self.trend_score(s) for s in scores)
        median = ranked[len(ranked) // 2]
        exposure = clamp(0.45 + 0.45 * median, 0.10, 1.0) * MAX_EXPOSURE
        if drawdown > DD_EXIT:
            exposure = 0.0
        elif drawdown > DD_HALVE:
            exposure *= 0.5

        candidates = [
            (score + (INCUMBENT_BONUS if symbol in held else 0.0), symbol)
            for symbol, score in scores.items()
            if score > MIN_SCORE and symbol not in stopped
            and self.bar >= self.cooldown_until.get(symbol, 0)
        ]
        candidates.sort(reverse=True)
        chosen = candidates[:MAX_NAMES]
        if not chosen or exposure <= 0:
            self.cached_targets = {}
            self.last_rebalance_bar = self.bar
            return {}

        # Equal base weights, tilted down for high volatility, capped.
        raw = {}
        for _score, symbol in chosen:
            raw[symbol] = clamp(0.005 / self.hourly_vol(symbol), 0.6, 1.15)
        scale = exposure / sum(raw.values())
        targets = {symbol: min(MAX_WEIGHT, weight * scale)
                   for symbol, weight in raw.items()}

        # Stage the first deployment in two tranches a few bars apart: it
        # avoids committing everything to the very first signal (which, with
        # no warm-up, rests on a handful of bars) and it spreads entry timing.
        if self.first_trade_bar is None:
            self.first_trade_bar = self.bar
        if self.bar - self.first_trade_bar < 4:
            targets = {symbol: weight * 0.6 for symbol, weight in targets.items()}
        self.cached_targets = dict(targets)
        self.last_rebalance_bar = self.bar
        return targets


STRATEGY = Strategy()


def on_batch(state, batch):
    STRATEGY.bar += 1
    for bar in batch["bars"]:
        STRATEGY.observe(bar["symbol"], int(bar["c"]))
    STRATEGY.trades_seen += sum(
        1 for fill in batch["fills"] if fill.get("status") == "filled")
    if state.warming_up:
        return []

    equity = state.equity
    held = {symbol: state.value(symbol, holding.qty)
            for symbol, holding in state.positions.items()}
    targets = STRATEGY.target_weights(equity, set(held))

    orders = []
    cash = state.cash
    # Sells first in the list (their proceeds still cannot fund same-bar
    # buys; the exposure cap leaves cash for rotation, and any remainder is
    # bought next bar when the target is recomputed).
    for symbol in sorted(held):
        current = held[symbol] / equity if equity else 0.0
        gap = current - targets.get(symbol, 0.0)
        if gap > REBALANCE_BAND or (targets.get(symbol, 0.0) == 0.0 and gap > EXIT_BAND):
            fraction = min(1.0, gap / current) if current else 0.0
            qty = int(state.positions[symbol].qty * fraction)
            if qty > 0 and state.value(symbol, qty) >= MIN_NOTIONAL:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
    for symbol in sorted(targets):
        current = held.get(symbol, 0) / equity if equity else 0.0
        gap = targets[symbol] - current
        if gap > REBALANCE_BAND:
            spend = min(int(gap * equity), cash, state.weight_room(symbol))
            if spend >= MIN_NOTIONAL:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": spend,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                cash -= spend
    return orders[: state.hello["caps"]["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
