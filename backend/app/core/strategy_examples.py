"""Example strategies shipped as normal entries in the Strategy Library.

Each entry can be loaded/edited/saved/deleted like any user strategy; there is no separate
"examples" silo in the UI.  The catalogue exercises the accounting engine's different features:
whole shares, shorting + 102% collateral, cash parking, liquidity filters, futures rollovers
and per-strategy settings overrides.
"""

from __future__ import annotations

from typing import Any

EQUAL_WEIGHT = """# Equal-weight every tradable name in the current universe.

def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""

MOMENTUM = """# Top-N cross-sectional momentum: hold the strongest TOP_N names by 3-month return.
WARMUP_DAYS = 150
REBALANCE_FREQUENCY = "monthly"
LOOKBACK = 63
TOP_N = 10


def on_rebalance(snapshot):
    scores = {}
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        if close[-LOOKBACK - 1] <= 0:
            continue
        scores[sym] = float(close[-1] / close[-LOOKBACK - 1] - 1.0)
    picked = sorted(scores, key=lambda s: scores[s], reverse=True)[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {s: weight for s in picked}
"""

TREND = """# 200-day trend filter: equal-weight names trading above their 200-day moving average.
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
MA_WINDOW = 200


def on_rebalance(snapshot):
    picked = []
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < MA_WINDOW:
            continue
        close = bars["close"].to_numpy(dtype=float)
        window = close[-MA_WINDOW:]
        if window[-1] > window.mean():
            picked.append(sym)
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {s: weight for s in picked}
"""

LOW_VOL = """# Low-volatility anomaly: hold the lowest-volatility TOP_N names (60-day realized vol).
WARMUP_DAYS = 110
REBALANCE_FREQUENCY = "monthly"
LOOKBACK = 60
TOP_N = 10


def on_rebalance(snapshot):
    vols = {}
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        window = close[-LOOKBACK - 1:]
        prev = window[:-1]
        if (prev <= 0).any():
            continue
        returns = window[1:] / prev - 1.0
        vols[sym] = float(np.std(returns))
    picked = sorted(vols, key=lambda s: vols[s])[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {s: weight for s in picked}
"""

LONG_SHORT_LOW_VOL = """# Dollar-neutral long/short low-volatility: long lowest-vol names, short highest-vol names.
# Exercises short selling, 102% restricted-collateral accounting, borrow fees and short dividends.
WARMUP_DAYS = 110
REBALANCE_FREQUENCY = "monthly"
LOOKBACK = 60
LEG_SIZE = 0.5


def on_rebalance(snapshot):
    vols = {}
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        window = close[-LOOKBACK - 1:]
        prev = window[:-1]
        if (prev <= 0).any():
            continue
        returns = window[1:] / prev - 1.0
        vols[sym] = float(np.std(returns))
    ordered = sorted(vols, key=lambda s: vols[s])
    if len(ordered) < 4:
        return {}
    n = max(1, min(10, len(ordered) // 4))
    longs = ordered[:n]
    shorts = ordered[-n:]
    out = {s: LEG_SIZE / n for s in longs}
    for s in shorts:
        out[s] = -LEG_SIZE / n
    return out
"""

CASH_PARKING = """# Cash-parking demo: hold no securities so the ledger sweeps idle cash into parked cash
# earning the policy rate minus the parking spread (SOFR/CORRA proxy from Settings).
REBALANCE_FREQUENCY = "daily"


def on_rebalance(snapshot):
    return {}
"""

LIQUIDITY_FILTERED = """# Liquidity-filtered equal weight: skip penny/low-ADV/nanocap names explicitly in code
# (in addition to the Settings-level min price / min ADV / ADV participation cap filters).
WARMUP_DAYS = 45
REBALANCE_FREQUENCY = "monthly"
MIN_PRICE = 2.0
MIN_ADV_DOLLARS = 2_000_000.0


def on_rebalance(snapshot):
    picked = []
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < 30:
            continue
        close = bars["close"].to_numpy(dtype=float)
        volume = bars["volume"].to_numpy(dtype=float)
        if close[-1] < MIN_PRICE:
            continue
        adv = float(np.mean(close[-30:] * volume[-30:]))
        if adv < MIN_ADV_DOLLARS:
            continue
        picked.append(sym)
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {s: weight for s in picked}
"""

SHORT_TERM_REVERSAL = """# Short-term reversal: buy the worst recent 5-day performers, equal-weight the top N.
WARMUP_DAYS = 30
REBALANCE_FREQUENCY = "weekly"
LOOKBACK = 5
TOP_N = 10


def on_rebalance(snapshot):
    scores = {}
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        if close[-LOOKBACK - 1] <= 0:
            continue
        scores[sym] = float(close[-1] / close[-LOOKBACK - 1] - 1.0)
    picked = sorted(scores, key=lambda s: scores[s])[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {s: weight for s in picked}
"""

FUTURES_TREND_ROLL = """# Futures trend demo: trade the continuous S&P 500 futures alias `&ES`.
# The engine resolves the actual dated contract and rolls it automatically using Settings
# (futures_contract_offset=0 front month, futures_roll_days_before_expiry=5 by default).
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
MA_WINDOW = 200


def on_rebalance(snapshot):
    bars = snapshot.bars["&ES"]
    if len(bars) < MA_WINDOW:
        return {}
    close = bars["close"].to_numpy(dtype=float)
    window = close[-MA_WINDOW:]
    if window[-1] > window.mean():
        return {"&ES": 0.25}
    return {}
"""

LONGER_DATED_FUTURES = """# Longer-dated futures demo: use the same &ES signal but prefer the next deferred contract
# via a per-strategy settings override (global Settings remain untouched).
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
MA_WINDOW = 200

STRATEGY_SETTINGS = {
    "futures_contract_offset": 1,
    "futures_roll_days_before_expiry": 5,
}


def on_rebalance(snapshot):
    bars = snapshot.bars["&ES"]
    if len(bars) < MA_WINDOW:
        return {}
    close = bars["close"].to_numpy(dtype=float)
    window = close[-MA_WINDOW:]
    if window[-1] > window.mean():
        return {"&ES": 0.25}
    return {}
"""

PER_STRATEGY_SETTINGS = """# Shows per-strategy code overrides: these apply only to this strategy's run and do not
# modify the global Settings page.
STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.25,
    "min_cash_pct": 0.05,
    "rebalance_frequency": "weekly",
    "slippage_bps": 10,
}


def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""

STRATEGY_EXAMPLES: list[dict[str, Any]] = [
    {
        "id": "example_equal_weight",
        "name": "Equal Weight",
        "description": "Equal-weight every name in the chosen universe.",
        "code": EQUAL_WEIGHT,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_momentum_top_n",
        "name": "Top-N Momentum (3-month)",
        "description": "Monthly top-10 names by trailing 3-month return.",
        "code": MOMENTUM,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_trend_200d",
        "name": "200-Day Trend Filter",
        "description": "Monthly equal-weight names above their 200-day moving average.",
        "code": TREND,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_low_volatility",
        "name": "Low Volatility",
        "description": "Monthly bottom-10 realized-volatility names.",
        "code": LOW_VOL,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_long_short_low_vol",
        "name": "Long/Short Low Volatility (Dollar-Neutral)",
        "description": "Long low-vol names, short high-vol names; exercises shorting + 102% collateral.",
        "code": LONG_SHORT_LOW_VOL,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_cash_parking",
        "name": "Cash Parking / Sweep Demo",
        "description": "Holds cash so the ledger sweeps into parked cash and accrues policy-rate interest.",
        "code": CASH_PARKING,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_liquidity_filtered",
        "name": "Liquidity-Filtered Equal Weight",
        "description": "Excludes low-price and low-ADV nanocap names, then equal-weights the rest.",
        "code": LIQUIDITY_FILTERED,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_short_term_reversal",
        "name": "Short-Term Reversal (Weekly)",
        "description": "Weekly buy of the worst recent 5-day performers.",
        "code": SHORT_TERM_REVERSAL,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_futures_trend_roll",
        "name": "ES Futures Trend + Auto Roll (Front)",
        "description": "Trades continuous &ES; engine selects actual contract and rolls per Settings.",
        "code": FUTURES_TREND_ROLL,
        "symbols": ["&ES"],
    },
    {
        "id": "example_longer_dated_futures",
        "name": "ES Futures Trend + Auto Roll (Longer-Dated)",
        "description": "Same &ES signal but STRATEGY_SETTINGS selects the next deferred contract.",
        "code": LONGER_DATED_FUTURES,
        "symbols": ["&ES"],
    },
    {
        "id": "example_per_strategy_settings",
        "name": "Per-Strategy Settings Override Demo",
        "description": "Equal weight with code-only leverage/cash/frequency overrides.",
        "code": PER_STRATEGY_SETTINGS,
        "universe_index": "S&P TSX 60",
    },
]


def list_examples() -> list[dict[str, Any]]:
    return [dict(ex) for ex in STRATEGY_EXAMPLES]
