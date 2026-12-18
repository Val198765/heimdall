# Writing a strategy

A practical manual for writing `on_rebalance` code in the Strategy Console -- what the engine
hands you, what you're allowed to do with it, how to make it fast, and worked examples covering
every pattern in the built-in library. For *why* the engine is shaped this way (alpha/beta
layering, the no-lookahead guarantee, timing model), see [ARCHITECTURE.md](ARCHITECTURE.md) --
this doc is the "how do I write one" companion to that "how does the engine work" doc.

---

## 1. The contract

A strategy is exactly one function:

```python
def on_rebalance(snapshot):
    # ... your logic ...
    return {"AAPL": 0.6, "MSFT": 0.4}
```

- **Input**: a `MarketSnapshot` with two attributes: `snapshot.as_of` (the signal date) and
  `snapshot.bars` (a dict-like mapping of `symbol -> DataFrame`, columns `open, high, low, close,
  volume`, indexed by date). `snapshot.bars[symbol]` only ever contains rows up to and including
  `as_of` -- there is no way to accidentally see tomorrow's close. This is enforced by the engine,
  not a convention you have to remember.
- **Output**: `dict[str, float]` -- target portfolio weights as of the next trade. A symbol you
  omit is implicitly weight 0 (flat), and returning `{}` on every day is valid too (100% cash /
  cash-parking strategies). This is the *only* thing `on_rebalance` does: it doesn't place
  orders, doesn't see fills, doesn't know about costs -- the engine handles all of that around it.

### Weight semantics

- **Positive weight** = long, **negative weight** = short. `{"AAPL": 0.3, "XOM": -0.2}` is 30%
  NAV long AAPL, 20% NAV short XOM.
- Weights don't need to sum to 1. `sum(abs(weights.values()))` is your gross exposure -- sum to
  1.0 for a fully-invested long-only book, 0.5/0.5 split for a dollar-neutral long/short book,
  anything under 1.0 to hold cash, anything over 1.0 for leverage (subject to the run's
  `max_gross_leverage`).
- Same function runs in backtest today and (eventually) live -- don't write logic that only makes
  sense in one context (e.g. don't special-case "if this is a backtest").

### Timing model

You compute weights using data up to and including day N (`as_of == N`). The engine executes at
day N+1's close, so the position is only "live" starting N+1, and its first realized return is
the move from N+1's close to N+2's close. You cannot trade on the same bar you just scored --
this two-day gap is a property of end-of-day data, not something to work around.

---

## 2. What's in scope while your code runs

The exec namespace has `pd` (pandas) and `np` (numpy) available, plus a trimmed set of builtins:
`bool, dict, float, int, list, set, str, tuple, frozenset, abs, all, any, enumerate, filter, iter,
len, map, max, min, next, range, reversed, round, sorted, sum, zip, getattr, hasattr, isinstance,
issubclass, type, print`, and the common exception types (`ValueError`, `KeyError`, etc). No file
I/O, no `import`, no network access, no `open()`. This is a trusted-operator research console
(you're running your own code), not a hardened multi-tenant sandbox -- see
[ARCHITECTURE.md](ARCHITECTURE.md) for the exact trust model and its limits.

Two optional module-level declarations, read once when your code is compiled:

```python
WARMUP_DAYS = 400          # calendar days of history to pre-fetch before `start`
REBALANCE_FREQUENCY = "monthly"   # "daily" | "weekly" | "monthly"
```

**`WARMUP_DAYS`**: a signal needing e.g. 273 trading days of lookback (12-1 momentum) will return
empty weights on every day until it has that much history. Declaring `WARMUP_DAYS` tells the
engine to fetch that much extra price history *before* your requested start date, so your first
real rebalance day already has data instead of silently sitting empty. Rule of thumb: trading
days × 1.45 to buffer for weekends/holidays (252 trading days ≈ 365 calendar days).

If the data source does not have enough pre-start history (for example a trial subscription that
only begins in Dec 2024, while the requested start plus warmup reaches earlier), the engine now
moves the effective simulation start forward to `data_coverage_start + WARMUP_DAYS` so trading
begins as soon as warmup is satisfied instead of baking a flat no-trade prefix into the result.
The returned `diagnostics.warmup` reports `requested_start`, `data_coverage_start`,
`effective_start`, `warmup_days` and `start_adjusted`; the run name and report period use the
effective dates. If the adjusted start is after the requested end the run returns a clear error
asking for a later end date or a smaller warmup/lookback.

**`REBALANCE_FREQUENCY`**: how often the engine actually calls `on_rebalance` for a new decision.
On the other days, the prior rebalance's weights carry forward unchanged (zero turnover, no new
cost) instead of re-querying you. Pick this based on your signal's natural horizon, not out of
habit:
- `"daily"` -- a fast-decaying signal (5-day reversal, RSI, anything that needs to react to
  yesterday's move) or anything where the target is inherently daily (a daily-reset leverage
  overlay).
- `"weekly"` -- a medium-horizon signal (20-60 day lookback) where the underlying estimate
  (realized vol, an EMA) moves slowly day to day.
- `"monthly"` -- a 6-12 month signal (12-1 momentum is the textbook example -- this is the actual
  academic convention, not a made-up default).

If you don't declare it, the run falls back to whatever the caller's default is (the Strategy
Console's global Settings, or a sleeve's own setting in a blend). Declaring it means your
strategy's natural cadence travels with the code instead of depending on whoever runs it to
remember to set it correctly.

### Per-strategy Settings overrides

For a run-only override without touching global Settings, declare `STRATEGY_SETTINGS` (or
top-level uppercase constants). Global Settings stay untouched; multi-sleeve books use global
book-level execution/cash settings while each sleeve keeps its own frequency/warmup.

```python
STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.2,
    "min_cash_pct": 0.05,
    "slippage_bps": 8,
    "rebalance_frequency": "monthly",
    "warmup_days": 150,
    "short_collateral_ratio": 1.02,
    "short_borrow_bps": 50,
    "cash_sweep_enabled": True,
    "futures_contract_offset": 1,          # 0 = front, 1 = next deferred, ...
    "futures_roll_days_before_expiry": 5,
}
```

### Shorts, cash parking and futures aliases

- **Shorts**: negative target weights open whole-share short positions. Sale proceeds post to
  cash but collateral equal to `short_collateral_ratio` × short market value (default **1.02 =
  102%**) is tracked as restricted cash per currency and is never spendable; covers release it.
  Borrow fees accrue via `short_borrow_bps`; short dividends are paid as expense.
- **Parked cash**: free operating cash is swept daily to `asset:parked_cash` earning policy rate
  minus parking spread (toggle with `cash_sweep_enabled`); trades/margin calls disinvest it
  automatically before FX conversion or borrowing.
- **Continuous futures**: target an alias like `{"&ES": 0.25}`. The engine resolves it to a
  dated contract using Settings `futures_contract_offset` (e.g. `1` holds the next deferred
  contract for longer-dated exposure) and rolls it `futures_roll_days_before_expiry` calendar
  days before first-notice/expiry, with close-old/open-new fills and a `futures_roll` event.
- **Unified examples**: the Strategy Library is pre-seeded with 11 editable examples (including
  a long/short low-vol book, cash-parking demo, ES futures front/longer-dated roll and a
  per-strategy override demo). They are ordinary saved strategies, not a separate silo.

---

## 3. Universe: fixed symbols vs. a dynamic index

A run provides exactly one of:
- **`symbols`** -- a fixed list (`["AAPL", "MSFT"]`). `snapshot.bars` always has the same keys
  every day (though a delisted name's DataFrame may simply stop growing).
- **`universe_index`** -- a Norgate watchlist/index name (`"S&P 500"`, `"Dow Jones Industrial
  Average"`, etc). `snapshot.bars` reflects that index's *actual point-in-time membership* --
  names that joined/left the index show up/disappear on the real historical date they did,
  avoiding survivorship bias.

With `universe_index`, an optional `enforce_membership_eligibility` flag changes what you're
allowed to do with a name that just left the index: off (default), it simply vanishes from
`snapshot.bars` the day it departs; on, a held position can only be sold/covered toward 0 (never
added to) once a name is no longer a current member, and a name can only be newly bought while
it's an actual current member. Turn this on if you're testing something that should behave like a
real fund with a mandate to only buy in-index names.

When a run uses `universe_index`, the accounting engine automatically attaches the index's own
Norgate price/total-return series (e.g. `$SPTSX60TR.ca` for `S&P TSX 60`) as a benchmark so the
result panel and fact sheet can show index performance alongside the portfolio plus ex-post
relative statistics (information ratio, tracking error, active return, beta, Jensen's alpha,
capture ratios, hit rate, etc.). Norgate publishes point-in-time membership flags but not daily
constituent weights, so this is an index-level comparison rather than weighted attribution.

---

## 4. Performance: what makes a strategy slow, and how to fix it

The single biggest performance lever in a strategy is **how expensive your own per-symbol scoring
is**, multiplied by (days × universe size). The engine's own per-day machinery (data slicing,
turnover/cost accounting) is already vectorized and cheap -- if a strategy is slow, it's almost
always the body of `on_rebalance`, not the engine around it. Concretely, this was measured
end-to-end on this codebase (see [ENGINE_ISSUES.md](ENGINE_ISSUES.md) for the full numbers):

| Per-symbol scoring style | Relative cost |
|---|---|
| `bars["close"].iloc[-1] / bars["close"].iloc[-60] - 1` (bare `.iloc` scalar reads) | 1x (baseline) |
| `closes.tail(60).pct_change().dropna().std()` (chained pandas) | ~15-18x slower |
| Same math, raw numpy (`np.diff`, `np.std`) | back down to ~1x |

**Why chained pandas is slow here**: each method call (`.tail()`, `.pct_change()`, `.dropna()`,
`.ewm()`) constructs a new Series/Index and pays fixed per-call overhead, *regardless of how
little data it operates on*. A 60-row window pays almost the same per-call tax as a 6000-row one.
Multiply that by every symbol, every rebalance day, and it dominates runtime on any full-universe
daily strategy.

### Two concrete rules

**Rule 1 -- bound your lookback window *before* any pandas transform, never after:**

```python
# Slow: pct_change() recomputes over the WHOLE history (which only grows across the
# backtest), even though you only want the last 60 days of it.
daily_returns = bars["close"].pct_change().dropna().tail(60)

# Fast: slice first, so the transform only ever touches 60 rows, regardless of how far
# into the backtest you are.
daily_returns = bars["close"].tail(61).pct_change().dropna()
```

**Rule 2 -- for a hot per-symbol loop, prefer raw numpy over chained pandas method calls.** This
is the fix applied to the Low-Volatility Anomaly, RSI(14), and MACD strategies in this library
(measured ~14-18x faster, bit-for-bit identical output -- see the code in
`backend/data/strategies.json` for the exact before/after). The general pattern:

```python
# Chained pandas (slow, ~15-18x)
window = closes.tail(LOOKBACK_DAYS + 1)
daily_returns = window.pct_change().dropna()
vol = daily_returns.std()          # sample std, ddof=1 by default

# Raw numpy (fast)
window = closes.to_numpy()[-(LOOKBACK_DAYS + 1):]
daily_returns = np.diff(window) / window[:-1]
daily_returns = daily_returns[~np.isnan(daily_returns)]
vol = np.std(daily_returns, ddof=1)   # match pandas' default ddof=1, not numpy's default ddof=0
```

The one gotcha: **`pandas.Series.std()` defaults to `ddof=1` (sample std), `numpy.std()` defaults
to `ddof=0` (population std)**. Forgetting `ddof=1` when porting pandas code to numpy silently
changes your numbers -- always pass it explicitly when matching existing pandas-based logic.

For an EWM-based signal (RSI's Wilder smoothing, MACD's EMAs), pandas' `.ewm(..., adjust=False)`
is a simple recursive filter you can reproduce with a small bounded Python loop -- cheaper than
the pandas call chain despite "using a loop," because the loop only runs over your bounded lookback
window (60-100 elements), not the whole history:

```python
def ewm(values, span):
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(values, dtype=float)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out
```

**When it's not worth optimizing**: a strategy over a small universe (Dow's 30 names) or a slow
`REBALANCE_FREQUENCY` (monthly cuts the number of scoring passes ~21x vs. daily on its own) may
never get slow enough to matter. Reach for the numpy rewrite when a strategy runs over a large
universe (S&P 500) at a fast cadence (daily/weekly) and you can feel it.

---

## 5. Saving and reusing a strategy

Hit **Save** in the Strategy Console to persist `{name, code, symbols/universe_index}` to the
strategy library. A saved strategy can then be picked (including several at once) as a sleeve in
**Portfolio Builder** or **Risk & Optimization**, instead of re-pasting code every time. Each
sleeve in a blend runs independently -- if multiple saved strategies declare different
`REBALANCE_FREQUENCY` values, each one runs at its own cadence within the same blend.

---

## 6. Diagnostics and error handling

**"Run weights"** shows raw `{date, weights}` output day by day -- useful for sanity-checking a
signal before running a full backtest. **"Run backtest"** runs it through the full engine
(costs, benchmark, metrics). Both report diagnostics:

- `elapsed_seconds` -- wall time for the run.
- `empty_weight_days` -- days your strategy returned `{}`. All-empty days are allowed (`{}` means
  100% cash, useful for cash-parking demos); if every day is empty unintentionally, this counter
  is the clue that your lookback window needs more history than the run window provides (raise
  `WARMUP_DAYS`, widen `lookback_days`, or push `start` later).
- `warmup` -- requested vs effective start, data-coverage start and whether the start was moved
  forward because pre-start history was unavailable; also `execution_capacity` when the book
  ended up mostly in cash because ADV caps / residual expiry / min-ADV filters clipped orders.
- `effective_lookback_days` -- `max(your WARMUP_DAYS, any caller-supplied lookback_days)`, i.e.
  how much extra history was actually pre-fetched.

Things that raise an error instead of running:
- Syntax errors in your code.
- No `on_rebalance` function defined, or it's not callable.
- `on_rebalance` returns something that isn't a `dict[str, float]`.
- Strategy code attempts an arbitrary import (only lazy internal NumPy/Pandas imports are
  supported; built-in `pd`/`np` cover normal strategy math).
- `on_rebalance` raises an exception on some day (the error message includes which date).
- Providing both (or neither) of `symbols`/`universe_index`.

---

## 7. Worked examples

Every example below is copy-pasteable into the Strategy Console. They're ordered from simplest to
most involved; several are drawn directly from the built-in strategy library
(`backend/data/strategies.json`), so you can also just load them there instead of retyping.

### Equal weight (no signal at all)

The minimal strategy -- equal-weights whatever's in the universe that day. Good smoke test for a
new universe/date range before writing real logic.

```python
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
```

### Single-asset leverage overlay (daily reset)

Targets a fixed multiple of NAV in one symbol every day -- the mechanic behind daily-reset
leveraged ETFs. `REBALANCE_FREQUENCY` is `"daily"` here by construction, not a tuning choice: a
"daily reset" target is meaningless at any other cadence.

```python
REBALANCE_FREQUENCY = "daily"

def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if not symbols:
        return {}
    return {symbols[0]: 2.0}   # always 2.0x NAV in the first (only) symbol
```

### Trend rotation (200-day moving average filter)

A rules-based regime filter applied name-by-name: long an equal-weight slice of every name
trading above its own 200-day average, flat on the rest. A slow filter like this doesn't need
daily re-checking.

```python
WARMUP_DAYS = 300         # ~200 trading days, buffered for weekends/holidays
REBALANCE_FREQUENCY = "monthly"

def on_rebalance(snapshot):
    weights = {}
    for s, df in snapshot.bars.items():
        if len(df) < 200:
            continue
        ma200 = df["close"].tail(200).mean()
        if df["close"].iloc[-1] > ma200:
            weights[s] = 1.0
    if not weights:
        return {}
    equal_weight = 1.0 / len(weights)
    return {s: equal_weight for s in weights}
```

### Volatility targeting overlay

Scales a single asset's exposure so trailing realized vol matches a target, capped at 3x gross --
the "risk control" mechanic behind managed-vol products. Note the lookback slice happens *before*
`pct_change()` (Rule 1 above).

```python
WARMUP_DAYS = 35
REBALANCE_FREQUENCY = "weekly"

def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if not symbols:
        return {}
    s = symbols[0]
    closes = snapshot.bars[s]["close"]
    if len(closes) < 21:
        return {s: 1.0}
    daily_returns = closes.tail(21).pct_change().dropna()
    realized_vol = daily_returns.std() * (252 ** 0.5)
    if not realized_vol or realized_vol != realized_vol:  # NaN guard
        return {s: 1.0}
    target_vol = 0.10
    leverage = min(3.0, target_vol / realized_vol)
    return {s: leverage}
```

### Cross-sectional momentum (proportional conviction)

Unlike a binary in/out decile filter, this weights each name *proportionally* to its momentum
score -- conviction varies continuously, which is what makes an information-coefficient
measurement meaningful (a strategy that's always binary in/out has much less differentiated
conviction to correlate against subsequent returns).

```python
WARMUP_DAYS = 100
REBALANCE_FREQUENCY = "monthly"

def on_rebalance(snapshot):
    scores = {}
    for s, df in snapshot.bars.items():
        if len(df) < 60:
            continue
        scores[s] = df["close"].iloc[-1] / df["close"].iloc[-60] - 1
    if not scores:
        return {}
    total = sum(abs(v) for v in scores.values())
    if total == 0:
        return {}
    return {s: v / total for s, v in scores.items()}
```

### 12-1 momentum (long-only decile, Jegadeesh-Titman)

The textbook academic construction: rank by trailing 12-month return, skipping the most recent
month to avoid the well-documented short-term reversal effect. Monthly rebalance is the standard
convention for this signal, not an arbitrary choice.

```python
WARMUP_DAYS = 400   # ~273 trading days (252 + 21 skip), buffered
REBALANCE_FREQUENCY = "monthly"

def on_rebalance(snapshot):
    LOOKBACK_DAYS, SKIP_DAYS, TOP_DECILE = 252, 21, 0.10
    scores = {}
    for symbol, bars in snapshot.bars.items():
        closes = bars["close"]
        if len(closes) < LOOKBACK_DAYS + SKIP_DAYS + 1:
            continue
        past_price = closes.iloc[-(LOOKBACK_DAYS + SKIP_DAYS + 1)]
        skip_price = closes.iloc[-(SKIP_DAYS + 1)]
        if past_price <= 0:
            continue
        scores[symbol] = skip_price / past_price - 1.0
    if not scores:
        return {}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top = ranked[:max(1, int(len(ranked) * TOP_DECILE))]
    weight = 1.0 / len(top)
    return {symbol: weight for symbol, _ in top}
```

### Dollar-neutral long/short (the L/S variant of the above)

Same ranking, but long the top decile *and* short the bottom decile, scaled to 0.5x gross on each
side -- a genuine long/short book, not a long-only tilt. This exercises the short-sale collateral
model when run in Portfolio Builder.

```python
WARMUP_DAYS = 400
REBALANCE_FREQUENCY = "monthly"

def on_rebalance(snapshot):
    LOOKBACK_DAYS, SKIP_DAYS, DECILE = 252, 21, 0.10
    scores = {}
    for symbol, bars in snapshot.bars.items():
        closes = bars["close"]
        if len(closes) < LOOKBACK_DAYS + SKIP_DAYS + 1:
            continue
        past_price = closes.iloc[-(LOOKBACK_DAYS + SKIP_DAYS + 1)]
        skip_price = closes.iloc[-(SKIP_DAYS + 1)]
        if past_price <= 0:
            continue
        scores[symbol] = skip_price / past_price - 1.0
    if not scores:
        return {}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    n = max(1, int(len(ranked) * DECILE))
    top, bottom = ranked[:n], ranked[-n:]
    weights = {}
    long_w, short_w = 0.5 / len(top), -0.5 / len(bottom)
    for symbol, _ in top:
        weights[symbol] = long_w
    for symbol, _ in bottom:
        weights[symbol] = weights.get(symbol, 0.0) + short_w
    return weights
```

### Short-term reversal

The opposite horizon from 12-1 momentum: long the biggest recent losers (5-day return), betting
on a short-horizon bounce-back. Needs to react daily, or the signal goes stale.

```python
WARMUP_DAYS = 15
REBALANCE_FREQUENCY = "daily"

def on_rebalance(snapshot):
    LOOKBACK_DAYS, BOTTOM_DECILE = 5, 0.10
    scores = {}
    for symbol, bars in snapshot.bars.items():
        closes = bars["close"]
        if len(closes) < LOOKBACK_DAYS + 1:
            continue
        past_price = closes.iloc[-(LOOKBACK_DAYS + 1)]
        if past_price <= 0:
            continue
        scores[symbol] = closes.iloc[-1] / past_price - 1.0
    if not scores:
        return {}
    ranked = sorted(scores.items(), key=lambda kv: kv[1])
    bottom = ranked[:max(1, int(len(ranked) * BOTTOM_DECILE))]
    weight = 1.0 / len(bottom)
    return {symbol: weight for symbol, _ in bottom}
```

### Low-volatility anomaly (numpy-optimized, full-universe daily signal)

Ranks by trailing realized volatility, long the *least* volatile decile -- the well-documented
tendency for lower-risk stocks to deliver better risk-adjusted returns than CAPM predicts. Shown
here in its fast raw-numpy form (see Section 4) since this is exactly the kind of full-universe,
per-symbol-scoring strategy where the numpy rewrite matters most.

```python
WARMUP_DAYS = 100
REBALANCE_FREQUENCY = "weekly"   # a 60-day vol estimate moves slowly day to day

def on_rebalance(snapshot):
    LOOKBACK_DAYS, BOTTOM_DECILE = 60, 0.10
    vols = {}
    for symbol, bars in snapshot.bars.items():
        closes = bars["close"]
        if len(closes) < LOOKBACK_DAYS + 1:
            continue
        window = closes.to_numpy()[-(LOOKBACK_DAYS + 1):]
        daily_returns = np.diff(window) / window[:-1]
        daily_returns = daily_returns[~np.isnan(daily_returns)]
        if len(daily_returns) < 2:
            continue
        vols[symbol] = float(np.std(daily_returns, ddof=1))
    if not vols:
        return {}
    ranked = sorted(vols.items(), key=lambda kv: kv[1])
    bottom = ranked[:max(1, int(len(ranked) * BOTTOM_DECILE))]
    weight = 1.0 / len(bottom)
    return {symbol: weight for symbol, _ in bottom}
```

### RSI(14) mean reversion (numpy-optimized)

Ranks by 14-day Relative Strength Index, long the most oversold names. Demonstrates the raw-numpy
Wilder-smoothing pattern from Section 4 -- a bounded recursive loop instead of chained `.ewm()`
calls.

```python
WARMUP_DAYS = 60
REBALANCE_FREQUENCY = "daily"   # an oscillator needs to react daily to stay useful

def on_rebalance(snapshot):
    RSI_PERIOD, LOOKBACK_WINDOW, BOTTOM_DECILE = 14, 60, 0.10

    def wilder_average(values, period):
        alpha = 1.0 / period
        avg = values[0]
        for v in values[1:]:
            avg = alpha * v + (1.0 - alpha) * avg
        return avg

    rsi_scores = {}
    for symbol, bars in snapshot.bars.items():
        closes = bars["close"].tail(LOOKBACK_WINDOW).to_numpy()
        if len(closes) < RSI_PERIOD + 1:
            continue
        delta = np.diff(closes)
        gain = np.clip(delta, 0.0, None)
        loss = np.clip(-delta, 0.0, None)
        avg_gain = wilder_average(gain, RSI_PERIOD)
        avg_loss = wilder_average(loss, RSI_PERIOD)
        rsi = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
        rsi_scores[symbol] = rsi
    if not rsi_scores:
        return {}
    ranked = sorted(rsi_scores.items(), key=lambda kv: kv[1])
    bottom = ranked[:max(1, int(len(ranked) * BOTTOM_DECILE))]
    weight = 1.0 / len(bottom)
    return {symbol: weight for symbol, _ in bottom}
```

### MACD(12,26,9) trend rotation (numpy-optimized)

Equal-weights every name whose fast EMA sits above its slow EMA's signal line -- a classic
bullish-crossover filter. Same raw-numpy EMA pattern as RSI above, chained three times (fast,
slow, signal).

```python
WARMUP_DAYS = 90
REBALANCE_FREQUENCY = "weekly"   # an EMA-based filter doesn't need daily precision

def on_rebalance(snapshot):
    FAST, SLOW, SIGNAL, LOOKBACK_WINDOW = 12, 26, 9, 100

    def ema(values, span):
        alpha = 2.0 / (span + 1.0)
        out = np.empty_like(values, dtype=float)
        out[0] = values[0]
        for i in range(1, len(values)):
            out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
        return out

    weights = {}
    for symbol, bars in snapshot.bars.items():
        closes = bars["close"].tail(LOOKBACK_WINDOW).to_numpy()
        if len(closes) < SLOW + SIGNAL:
            continue
        macd_line = ema(closes, FAST) - ema(closes, SLOW)
        signal_line = ema(macd_line, SIGNAL)
        if macd_line[-1] > signal_line[-1]:
            weights[symbol] = 1.0
    if not weights:
        return {}
    equal_weight = 1.0 / len(weights)
    return {s: equal_weight for s in weights}
```

---

## 8. Checklist before you hit "Run backtest"

- [ ] Declared `WARMUP_DAYS` if your signal needs lookback history (avoids empty-weight days).
- [ ] Declared `REBALANCE_FREQUENCY` matching your signal's natural horizon.
- [ ] Sliced to your lookback window *before* any pandas transform (Rule 1), not after.
- [ ] If scoring every symbol in a large universe (S&P 500) at a fast cadence (daily/weekly),
      used raw numpy instead of chained pandas calls in the hot loop (Rule 2) -- and if you ported
      a `.std()` call, double-checked `ddof=1` to match pandas' default.
- [ ] Returns `dict[str, float]`, not a list, Series, or anything else.
- [ ] Tested with "Run weights" first over a short window before committing to a full backtest.
