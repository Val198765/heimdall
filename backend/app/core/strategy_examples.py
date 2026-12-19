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

ML_RIDGE = """# AI/ML example: cross-sectional Ridge regression predicts 21-day forward returns from
# momentum, volatility, moving-average gap and volume-trend features built strictly from
# data available up to each rebalance date (via `ml.build_panel`). Monthly refit, long top-N.
WARMUP_DAYS = 560
REBALANCE_FREQUENCY = "monthly"
MAX_HISTORY = 360
LABEL_HORIZON = 21
TOP_N = 10
MIN_ROWS = 220


def _panel(snapshot):
    bars = {}
    for sym in snapshot.bars.keys():
        df = snapshot.bars[sym]
        if df is None or len(df) < 130:
            continue
        cols = ["close", "volume"] if "volume" in df.columns else ["close"]
        bars[sym] = df[cols].iloc[-MAX_HISTORY:]
    if len(bars) < 6:
        return None
    return ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=LABEL_HORIZON)


def on_rebalance(snapshot):
    panel = _panel(snapshot)
    if panel is None or len(panel) < MIN_ROWS:
        return {}
    model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))
    try:
        model.fit(panel)
    except Exception:
        return {}
    return model.weights(panel, top_n=TOP_N, gross=1.0)
"""

ML_LOGISTIC = """# AI/ML example: logistic classifier predicts whether each name's next 21-day return is
# positive using cross-sectional momentum/volatility/volume features; long the highest
# predicted probabilities. Features are built only from history up to snapshot.as_of.
WARMUP_DAYS = 560
REBALANCE_FREQUENCY = "monthly"
MAX_HISTORY = 360
LABEL_HORIZON = 21
TOP_N = 10
MIN_ROWS = 220


def _panel(snapshot):
    bars = {}
    for sym in snapshot.bars.keys():
        df = snapshot.bars[sym]
        if df is None or len(df) < 130:
            continue
        cols = ["close", "volume"] if "volume" in df.columns else ["close"]
        bars[sym] = df[cols].iloc[-MAX_HISTORY:]
    if len(bars) < 6:
        return None
    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=LABEL_HORIZON)
    if panel.empty:
        return panel
    panel = panel.copy()
    panel["direction"] = (panel["forward_return"] > 0).astype(float)
    panel.loc[panel["forward_return"].isna(), "direction"] = np.nan
    return panel


def on_rebalance(snapshot):
    panel = _panel(snapshot)
    if panel is None or len(panel) < MIN_ROWS:
        return {}
    model = ml.CrossSectionalModel(
        ml.LogisticClassifier(l2=1.0, learning_rate=0.25, epochs=220),
        label_column="direction",
    )
    try:
        model.fit(panel)
    except Exception:
        return {}
    return model.weights(panel, top_n=TOP_N, gross=1.0)
"""

ML_RIDGE_LONG_SHORT = """# AI/ML long/short example: cross-sectional Ridge forecast; long top 5 predicted names and
# short bottom 5 names (dollar-neutral, 50% gross per leg). Exercises short collateral and
# borrow accounting inside the same ML pipeline.
WARMUP_DAYS = 560
REBALANCE_FREQUENCY = "monthly"
MAX_HISTORY = 360
LABEL_HORIZON = 21
TOP_N = 5
MIN_ROWS = 220
RECOMMENDED_MARGIN_MODE = "reg_t"


def _panel(snapshot):
    bars = {}
    for sym in snapshot.bars.keys():
        df = snapshot.bars[sym]
        if df is None or len(df) < 130:
            continue
        cols = ["close", "volume"] if "volume" in df.columns else ["close"]
        bars[sym] = df[cols].iloc[-MAX_HISTORY:]
    if len(bars) < 10:
        return None
    return ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=LABEL_HORIZON)


def on_rebalance(snapshot):
    panel = _panel(snapshot)
    if panel is None or len(panel) < MIN_ROWS:
        return {}
    model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))
    try:
        model.fit(panel)
    except Exception:
        return {}
    return model.weights(panel, top_n=TOP_N, long_short=True, dollar_neutral=True, gross=1.0)
"""

BETA_CORE = """# Beta fund example: the single market/passive core of a layered project.
# Equal-weight the whole point-in-time index universe and mark the strategy as the beta fund.
REBALANCE_FREQUENCY = "monthly"
STRATEGY_SETTINGS = {"max_gross_leverage": 1.0}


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
    {
        "id": "example_ml_ridge_cross_sectional",
        "name": "ML Ridge Cross-Sectional (Long Top-N)",
        "description": "Cross-sectional Ridge forecast of 21-day returns from momentum/vol/volume features; monthly long top 10.",
        "code": ML_RIDGE,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_ml_logistic_classifier",
        "name": "ML Logistic Direction Classifier",
        "description": "Logistic classifier predicts positive 21-day returns from cross-sectional features; long top 10 probabilities.",
        "code": ML_LOGISTIC,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_ml_ridge_long_short",
        "name": "ML Ridge Long/Short (Dollar-Neutral)",
        "description": "Ridge forecast long top 5 / short bottom 5 predicted names; exercises short collateral with ML signals.",
        "code": ML_RIDGE_LONG_SHORT,
        "universe_index": "S&P TSX 60",
    },
    {
        "id": "example_beta_core",
        "name": "Beta Core — Index Equal Weight",
        "description": "Passive market/beta fund: equal-weight the point-in-time index universe as the project's single beta layer.",
        "code": BETA_CORE,
        "universe_index": "S&P TSX 60",
        "layer_type": "beta",
    },
]

EXAMPLES_VERSION = 3


def list_examples() -> list[dict[str, Any]]:
    return [dict(ex) for ex in STRATEGY_EXAMPLES]


def sync_example_library() -> dict[str, Any]:
    """Seed/update the Strategy Library with missing example entries once per catalogue version.

    Existing user strategies are never overwritten.  A small version marker under the app data
    directory prevents deleted examples from reappearing on every restart.
    """
    from datetime import datetime, timezone
    import json

    from app.core import strategy_store
    from app.core.atomic_store import write_text_atomic

    marker_path = strategy_store.STRATEGIES_PATH.parent / "strategy_examples_version.json"
    try:
        if marker_path.exists():
            current = int(json.loads(marker_path.read_text()).get("version", 0))
            if current >= EXAMPLES_VERSION:
                return {"version": current, "added": []}
    except Exception:
        pass
    added = strategy_store.add_examples_if_missing(STRATEGY_EXAMPLES)
    try:
        write_text_atomic(
            marker_path,
            json.dumps(
                {
                    "version": EXAMPLES_VERSION,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
            ),
        )
    except Exception:
        pass
    return {"version": EXAMPLES_VERSION, "added": [s.model_dump() for s in added]}
