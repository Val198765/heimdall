"""Small, readable example strategies served to the Strategy Console ("Load example…").

The saved strategy library starts empty; users can load one of these into the editor and save
it if they want it in their library.  All examples are long-only and work on any equity
index/watchlist or fixed symbol list.
"""

from __future__ import annotations

from typing import Any

EQUAL_WEIGHT = """# Equal-weight every tradable name in the current universe.
# Uses whole shares and the global Settings defaults; nothing else to configure.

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
LOOKBACK_DAYS = 63
TOP_N = 10


def on_rebalance(snapshot):
    scores = {}
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < LOOKBACK_DAYS + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        if close[-LOOKBACK_DAYS - 1] <= 0:
            continue
        scores[sym] = float(close[-1] / close[-LOOKBACK_DAYS - 1] - 1.0)
    picked = sorted(scores, key=lambda s: scores[s], reverse=True)[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {s: weight for s in picked}
"""

TREND = """# 200-day trend filter: equal-weight names trading above their 200-day moving average,
# otherwise stay in cash for the names that fail the filter.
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
LOOKBACK_DAYS = 60
TOP_N = 10


def on_rebalance(snapshot):
    vols = {}
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < LOOKBACK_DAYS + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        window = close[-LOOKBACK_DAYS - 1:]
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

STRATEGY_EXAMPLES: list[dict[str, Any]] = [
    {
        "id": "equal_weight",
        "name": "Example: Equal Weight",
        "description": "Equal-weight every name in the chosen universe.",
        "code": EQUAL_WEIGHT,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "momentum_top_n",
        "name": "Example: Top-N Momentum",
        "description": "Monthly top-10 names by trailing 3-month return.",
        "code": MOMENTUM,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "trend_200d",
        "name": "Example: 200-Day Trend Filter",
        "description": "Monthly equal-weight names above their 200-day moving average; otherwise cash.",
        "code": TREND,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "low_volatility",
        "name": "Example: Low Volatility",
        "description": "Monthly bottom-10 realized-volatility names.",
        "code": LOW_VOL,
        "universe_index": "S&P TSX 60",
    },
]


def list_examples() -> list[dict[str, Any]]:
    return [dict(ex) for ex in STRATEGY_EXAMPLES]
