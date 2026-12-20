# Heimdall Functions & Examples

A practical reference for **what is actually available** in Heimdall's human research
sandboxes and APIs, plus copy-paste worked examples for common research and strategy tasks.

This document was written against the current source of truth:

- `backend/app/research/notebook.py` — Research Lab notebook runtime (`data`, `plot`, safe builtins, kernel, limits)
- `backend/app/research/ml_framework.py` — `ml` helper API and saved model artifacts
- `backend/app/engine/runner.py` + `engine/strategy.py` — Strategy Console runtime, snapshot, declarations, builtins
- `backend/app/data/norgate_live_source.py` + `backend/app/data/norgate_live_feed.py` — bar columns and instrument metadata
- `backend/app/analytics/*`, `backend/app/api/risk.py`, `backend/app/api/backtest.py`, `backend/app/api/portfolio.py` — legacy fast-engine optimization/risk operations
- `backend/app/accounting/service.py`, `backend/app/api/accounting.py` — authoritative ledger-backed accounting engine and its optimization path
- `backend/app/mcp/*` — agent/MCP read/write/live tools (summary)

Companion guides: [USER_GUIDE.md](USER_GUIDE.md), [AGENT_GUIDE.md](AGENT_GUIDE.md),
[WRITING_STRATEGIES.md](WRITING_STRATEGIES.md), [ML_FRAMEWORK.md](ML_FRAMEWORK.md),
[ACCOUNTING.md](ACCOUNTING.md), [API.md](API.md), [MCP.md](MCP.md).

> **Scope / safety.** These are trusted-operator research sandboxes, not a hardened multi-tenant
> security boundary. They are not investment advice, and backtests are hypothetical simulations.
> Live trading is IBKR paper-only and never executed by strategy or notebook code.

---

## Table of contents

1. [Environments at a glance](#1-environments-at-a-glance)
2. [Research Lab notebooks](#2-research-lab-notebooks)
3. [Strategy Console runtime](#3-strategy-console-runtime)
4. [Optimization & risk operations](#4-optimization--risk-operations)
5. [Accounting, settings, exports & MCP tools](#5-accounting-settings-exports--mcp-tools)
6. [Best practices for optimized code](#6-best-practices-for-optimized-code)
7. [Worked examples index](#7-worked-examples-index)
8. [Common gotchas & unsupported assumptions](#8-common-gotchas--unsupported-assumptions)
9. [Source pointers](#9-source-pointers)

---

## 1. Environments at a glance

| Environment | What is injected / available | Data / columns | Engine | Key rules |
|---|---|---|---|---|
| **Research Lab notebook** (`/research`, `POST /api/research/execute`) | `pd`, `np`, `ml`, `data`, `plot`; notebook safe builtins (no `__import__`) | `data.bars(...)` returns live Norgate bars; default raw OHLC + `adj_*` columns; `adjusted=True` swaps OHLC to adjusted | Live Norgate HTTP per call via research service; nothing cached to disk | Persistent variables per `session_id`; last expression (or `result`) rendered; project data capped at Validation end while building **or frozen before OOS evaluation** |
| **Strategy Console / Portfolio & Layers / Risk & Optimization** (`/api/accounting/*`) | `pd`, `np`, `ml` (no `ml.save_model`); strategy safe builtins + restricted `__import__` for numpy/pandas roots; `on_rebalance(snapshot)` | `snapshot.as_of`; `snapshot.bars[sym]` = CAPITAL-adjusted OHLC as open/high/low/close, `volume`, `dividend`, `split_factor`, `split_ratio`, optional `adj_*`, `turnover`, `unadjusted_close`, futures `open_interest`/`delivery_month` | Authoritative ledger-backed accounting engine (`AccountingBacktestEngine`), whole shares / integer futures, T+1 auction execution | OOS hidden in every step until project freeze + one-time OOS recorded; dates immutable; frozen/deployed projects lock strategy/portfolio/risk pages (notebooks read-only too; live under construction) |
| **Legacy fast engine** (`/api/backtest/*`, `/api/portfolio/*`, `/api/risk/*`, MCP `run_backtest`/`optimize_portfolio` etc.) | `pd`, `np`, `ml` (no `save_model`); same strategy code contract | Legacy bars: index name `Date`; `open/high/low/close` CAPITAL-adjusted, `volume`, `turnover`, `unadjusted_close`, `dividend`, `split_ratio`, optional `open_interest` | Vectorised `BacktestEngine` (fast approximate research), optional `whole_shares=True` | Exposes extra analytics/optimizer modes not in the current accounting UI; `tax_model` only works with `whole_shares=True` here |
| **MCP / REST** | Same backend handlers as the UI; MCP stdio by default, optional token-gated HTTP `/mcp` | JSON responses; base64 exports/reports | Depends on tool: accounting tools use ledger engine; legacy research tools use legacy engine | Write tools and live tools opt-in; no MCP tool can place orders; audit log for accepted writes |

**No invented imports:** neither sandbox allows arbitrary `import`, file I/O, network calls, or
`open()`. Use the injected `pd`, `np`, `data`, `ml`, `plot` objects. In Strategy Console code the
only restricted `__import__` shim permits internal `numpy`/`pandas` lazy imports; use `np`/`pd`.

---

## 2. Research Lab notebooks

### 2.1 Runtime, kernel and serialization behavior

`POST /api/research/execute` takes `{code, session_id?, project_id?}` and executes one cell in
`NotebookExecutor`.

- **Injected names:** `pd` (pandas), `np` (numpy), `ml` (full notebook ML API including
  `save_model`), `data` (`DataAPI` instance), `plot` (chart helper).
- **Safe builtins (notebook only):**
  - Types: `bool`, `dict`, `float`, `int`, `list`, `set`, `str`, `tuple`, `frozenset`, `bytes`
  - Functional/math: `abs`, `all`, `any`, `enumerate`, `filter`, `iter`, `len`, `map`, `max`,
    `min`, `next`, `range`, `reversed`, `round`, `sorted`, `sum`, `zip`, `format`, `pow`, `divmod`,
    `slice`, `repr`, `chr`, `ord`, `bin`, `hex`, `oct`, `callable`, `hash`
  - Introspection: `getattr`, `hasattr`, `isinstance`, `issubclass`, `type`
  - IO/errors: `print`, `Exception`, `ValueError`, `TypeError`, `KeyError`, `IndexError`,
    `AttributeError`, `ZeroDivisionError`, `RuntimeError`, `StopIteration`, `ArithmeticError`,
    `NameError`, `ImportError`, `NotImplementedError`
  - **Not available:** `__import__`, `open`, `eval`, `exec`, `compile`, `input`, etc.
- **Kernel / sessions:** the same `session_id` keeps Python variables across cells in an
  in-memory LRU cache bounded to 64 sessions. Omitting `session_id` runs in a fresh ephemeral
  namespace. `POST /api/research/notebooks/{id}/kernel/reset` clears a notebook session.
- **Result serialization:** if the cell ends with an expression, that expression is evaluated and
  rendered; otherwise an assignment to `result` is rendered.
  - `pd.DataFrame` → table (first **200 rows**, `truncated` flag; datetime index reset as a column)
  - `pd.Series` → two-column table (`index`, value/name)
  - `plot(...)` spec → chart
  - `dict` / `list` / numpy arrays → JSON
  - primitives / strings → value/text; other objects → `repr`
  - `stdout` captured up to **30,000 characters**
  - errors return `{ok: false, error: "Type: message"}`; failed cells do not crash the kernel
- **Project OOS data limit:** when `project_id` is supplied, `data` gets a max date:
  - project `building` **or** `frozen` before `oos_evaluated` is recorded → capped at
    `splits.validation.end`
  - after the one-time OOS evaluation is recorded → no cap
  - explicit `end`/`start`/`as_of`/`index_details` dates past the cap raise `PermissionError`;
    omitted `end` in `data.bars` auto-clamps to the cap.
- **Trust model:** in-process `exec` for a single trusted local operator; no hard CPU/memory
  preemption. Use bounded lookbacks and reasonable universes.

### 2.2 `data` — `DataAPI` reference

All methods are attributes on the injected `data` object.

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `data.search` | `search(query: str, limit: int = 20) -> dict` | `{"securities": [{symbol, name, database, asset_class, delisted}], "indices": [{name, kind}]}` | Live Norgate catalog search; service clamps `limit` to 1–100; empty query returns indices only (securities `[]`) |
| `data.instrument` | `instrument(symbol: str) -> dict` | Dict copy of `Instrument` fields: `symbol`, `asset_class` (`AssetClass` enum), `currency`, `exchange`, `name`, `domicile`, `point_value` (`Decimal`), `tick_size` (`Decimal`), `initial_margin` (`Decimal`), `maintenance_margin` (`Decimal`), `lot_size` (int), `is_continuous` (bool), `futures_market`, `futures_session`, `last_trade_date` | Raises `ValueError` for unknown/unsupported symbols; futures values come from Norgate metadata (`point_value`, `tick_size`, `margin`, `first_notice_date`); continuous futures have `is_continuous=True` |
| `data.indices` | `indices() -> list[str]` | Sorted Norgate watchlist/index names | Watchlists ending in `" Current & Past"` are stripped to the index name |
| `data.index_members` | `index_members(index_name: str, as_of: str \| date \| None = None) -> pd.DataFrame` | DataFrame columns **`symbol`, `name`** | Point-in-time constituents when `as_of` given (latest membership date ≤ `as_of`); current members when omitted; unknown index raises `KeyError`; dates beyond project cap raise `PermissionError` |
| `data.index_details` | `index_details(index_name: str, as_of=None, start=None, end=None) -> dict` | `{name, as_of, members: [{symbol, name}], member_count, current_members: [{symbol, name}], current_member_count, changes, roster_count}` | `changes` is `None` unless `start` and `end` are given with `start < end`; otherwise `{start, end, added: [{symbol, name, date}], removed: [{symbol, name, date}], added_count, removed_count}`. Lists are capped at 200 entries each; counts are full. Dates beyond project cap raise `PermissionError` |
| `data.bars` | `bars(symbol: str, start=None, end=None, adjusted: bool = False) -> pd.DataFrame` | Date-indexed (normalized `DatetimeIndex`, sorted) DataFrame of daily bars | Defaults: `end` = today (or project cap); `start` = `end - 760 calendar days`. Raises `KeyError` if no data in range; `PermissionError` if explicit `end` or `start` is beyond project cap |
| `plot` | `plot(value, title: str = "", kind: str = "line") -> dict` | Chart spec `{__chart__, title, kind, series: [{name, points: [{date, value}]}]}` | Accepts `pd.Series`, `pd.DataFrame` (all numeric columns become series; non-numeric columns skipped), or `dict` (index → numeric value). Raises `TypeError` for other values. Pass directly as the cell's final expression to render |

**`data.bars` column reference** (columns depend on asset class / vendor data):

- Base normalized Norgate frame: **`open`, `high`, `low`, `close`, `volume`**
- Optional raw/vendor columns when returned: **`turnover`, `unadjusted_close`, `open_interest`,
  `delivery_month`**
- Always added by the source when available: **`dividend`** (filled 0.0), **`split_factor`**
  (inferred from CAPITAL/raw close ratio; 1.0 when no adjusted series)
- When the CAPITAL-adjusted series is available: **`adj_open`, `adj_high`, `adj_low`,
  `adj_close`**
- With `adjusted=False` (default): OHLC columns hold **raw/unadjusted** prices; `adj_*` columns
  sit alongside them.
- With `adjusted=True`: a **`close_raw`** column is added (the raw close), and `open`, `high`,
  `low`, `close` are replaced by `adj_*` when those columns exist (split-continuous signal
  prices). This is the mode to use for returns/signals/ML panels.
- Column presence is not guaranteed for every symbol: check `df.columns` / use
  `if "volume" in df.columns` rather than assuming optional columns exist.

### 2.3 `ml` — AI/ML API reference

`ml` is the same shared namespace in notebooks and strategy code, except `save_model` is present
**only in notebooks** (the strategy sandbox exposes read-only `load_model` / `list_models`).

| Function / object | Signature (defaults) | Returns / behavior |
|---|---|---|
| `ml.build_panel` | `build_panel(bars_by_symbol: Mapping[str, pd.DataFrame], *, feature_windows: tuple[int, ...] = (5, 21, 63), label_horizon: int = 21, include_volume: bool = True) -> pd.DataFrame` | MultiIndex `(date, symbol)` panel (index names `date`, `symbol`). Requires each input frame to have `close`; uses `volume` when present and `include_volume=True`. Features at date T use only data up to T. Invalid `label_horizon < 1` or no positive windows raises `ValueError`. Returns an empty frame with only `forward_return` if no valid symbols. |
| `ml.feature_columns` | `feature_columns(panel: pd.DataFrame, label_column: str = "forward_return") -> list[str]` | Numeric feature columns excluding the label column |
| `ml.weights_from_scores` | `weights_from_scores(scores: Mapping[str, float] \| pd.Series, *, top_n: int = 10, long_short: bool = False, dollar_neutral: bool = False, gross: float = 1.0) -> dict[str, float]` | Target weights. Long-only: top `top_n` by score, each `gross / n`. Long/short: triggered by either `long_short=True` **or** `dollar_neutral=True`; `n = max(1, min(top_n, len(scores)//2))`; longs = top `n`, shorts = bottom `n`, each leg gets `gross/2`, weight `±(gross/2)/n`. Returns `{}` if empty/`top_n < 1`/`gross <= 0` (or <2 names for long/short) |
| `ml.RidgeRegressor` | `RidgeRegressor(alpha: float = 10.0, fit_intercept: bool = True)` | `.fit(X, y) -> self`, `.predict(X) -> np.ndarray`; internal `StandardScaler`; attributes `coef_`, `intercept_`, `scaler_`; raises if `alpha < 0` or <2 finite rows |
| `ml.LogisticClassifier` | `LogisticClassifier(l2: float = 1.0, learning_rate: float = 0.25, epochs: int = 300, threshold: float = 0.5)` | `.fit(X, y) -> self`, `.predict_proba(X) -> np.ndarray`, `.predict(X) -> np.ndarray` (0/1 by `threshold`). Converts `y` to binary `y > 0`; deterministic full-batch gradient descent. Validates `l2 >= 0`, `learning_rate > 0`, `epochs >= 1` |
| `ml.StandardScaler` | `StandardScaler(mean_=None, scale_=None)` | `.fit(X)`, `.transform(X)`, `.fit_transform(X)`; replaces NaN/inf in transform output with 0.0; scale 1.0 for non-finite/near-zero std |
| `ml.CrossSectionalModel` | `CrossSectionalModel(model=None, *, label_column: str = "forward_return", read_only: bool = False)` | Wrapper that fits/evals/scores a cross-sectional panel. Defaults to `RidgeRegressor(alpha=10.0)` if `model=None`. |
| `ml.CrossSectionalModel.fit` | `fit(panel: pd.DataFrame, *, train_start=None, train_end=None, feature_columns: list[str] \| None = None) -> CrossSectionalModel` | Fits only on rows inside inclusive `[train_start, train_end]` with finite label and complete features. If `train_end` is given and `panel` has `label_date`, also requires `label_date <= train_end` (prevents label leakage into Validation). Stores ordered `feature_columns_`. Raises `RuntimeError` if `read_only`; `ValueError` if panel/label/features/rows invalid |
| `ml.CrossSectionalModel.predict_scores` | `predict_scores(panel: pd.DataFrame, *, as_of=None) -> pd.Series` | Scores the latest panel date `<= as_of` (or latest panel date); returns Series indexed by symbol, name `"score"`. Uses `predict_proba` as continuous scores when the estimator has it (logistic), otherwise `predict`. |
| `ml.CrossSectionalModel.weights` | `weights(panel, *, as_of=None, top_n: int = 10, long_short: bool = False, dollar_neutral: bool = False, gross: float = 1.0) -> dict[str, float]` | `weights_from_scores(predict_scores(panel, as_of=as_of), ...)`; returns `{}` when no scores |
| `ml.CrossSectionalModel.evaluate` | `evaluate(panel, *, start=None, end=None) -> dict` | `{n_dates, n_obs, ic, rank_ic, hit_rate}`: average daily Pearson `ic`, Spearman `rank_ic`, sign-agreement `hit_rate`; days with <3 usable rows or constant predictions/labels are skipped; `None` fields when nothing scorable. `end` also filters `label_date <= end` when `label_date` exists. |
| `ml.CrossSectionalModel.export_state` | `export_state() -> dict` | JSON-serializable state (`label_column`, `feature_columns`, `model_type`, `params`, `scaler`, `coef`, `intercept`); requires fitted model |
| `ml.CrossSectionalModel.from_state` | `from_state(state: Mapping, *, read_only: bool = True) -> CrossSectionalModel` | Rebuilds from JSON state; defaults to read-only |
| `ml.default_splits` | `default_splits(start=None, end=None, ratios=(0.6, 0.2, 0.2))` (alias of `default_date_splits`) | Returns a `DateSplits` model with `.train`, `.validation`, `.oos` `DateRange` objects (`.start`, `.end`) and `.as_dict()`; defaults `2025-06-02`→`2026-12-15`; requires at least 3 calendar days |
| `ml.save_model` | `save_model(name: str, model: CrossSectionalModel, *, description: str = "", metrics: Mapping \| None = None, overwrite: bool = False) -> dict` | **Notebooks only.** Requires a fitted `CrossSectionalModel` wrapping `RidgeRegressor` or `LogisticClassifier`. Writes plain JSON to `backend/data/ml_models.json` (no pickle/code). Same name raises `ValueError` unless `overwrite=True`. Returns summary: `id, name, description, model_type, label_column, feature_columns, n_features, metrics, created_at, updated_at` |
| `ml.load_model` | `load_model(identifier: str) -> CrossSectionalModel` | Loads by **id or name** read-only (`read_only=True`); `.fit(...)` raises `RuntimeError`; missing raises `KeyError` |
| `ml.list_models` | `list_models() -> list[dict]` | Saved model summaries (same fields as `save_model` return minus raw coefficients) |

**`ml.build_panel` exact columns:**

- `ret_1` — daily `close.pct_change(fill_method=None)` (non-positive closes become NaN)
- For every sorted unique positive window `w` in `feature_windows`:
  - `mom_{w}` — `close / close.shift(w) - 1`
  - `vol_{w}` — `rolling(w, min_periods=max(2, min(w, 10))).std(ddof=0) * sqrt(252)`
- `ma_gap_21` — `close / close.rolling(21, min_periods=10).mean() - 1`
- `ma_gap_63` — `close / close.rolling(63, min_periods=20).mean() - 1`
- `volume_trend` — only when `include_volume=True` and frame has `volume`:
  `log(mean_vol_5d / mean_vol_63d)` where both averages are positive
  (`rolling(5, min_periods=2)` / `rolling(63, min_periods=20)`; zero long average → NaN)
- `forward_return` — training label `close.shift(-label_horizon) / close - 1`
- `label_date` — the index date at which the label becomes known (`index.shift(-label_horizon)`)

Rows with all features NaN are dropped; `inf`/`-inf` are replaced with NaN. `feature_columns(panel)`
returns the ordered numeric feature names (all columns except `label_column` that are numeric,
so `label_date` is naturally excluded).

**Saved model endpoints:** `GET /api/ml-models` (summaries), `GET /api/ml-models/{id_or_name}`
(full record including `artifact` state), `DELETE /api/ml-models/{id_or_name}`. MCP:
`list_ml_models`, `get_ml_model`, resource `heimdall://ml-models`. Only `RidgeRegressor` and
`LogisticClassifier` inside `CrossSectionalModel` can be saved; tree/boosted/MLP models and
pickle artifacts are **not** supported.

### 2.4 Research Lab examples

#### Example R1 — Explore a symbol, PIT index, columns and chart

```python
# Research Lab notebook cell — uses only injected data/plot and safe builtins.
START = "2025-06-02"
END = "2026-03-04"   # keep <= Validation end while the project is building

found = data.search("RY", limit=5)
print("Securities:", found["securities"][:2])
print("Indices:", [i["name"] for i in found["indices"][:3]])

inst = data.instrument("RY.ca")
print(inst["name"], inst["currency"], inst["exchange"], inst["asset_class"])

bars = data.bars("RY.ca", start=START, end=END, adjusted=True)
print("Columns:", list(bars.columns))
print(bars[["close", "adj_close", "close_raw", "volume"]].tail(3))

members = data.index_members("S&P TSX 60", as_of=END)
print(len(members), members.head(5))

details = data.index_details("S&P TSX 60", as_of=END, start=START, end=END)
print("Roster:", details["roster_count"], "Members:", details["member_count"])
if details["changes"] is not None:
    ch = details["changes"]
    print("Added:", ch["added_count"], "Removed:", ch["removed_count"])
    print("Sample removals:", ch["removed"][:5])

plot(bars["adj_close"], title="RY.ca adjusted close")
```

#### Example R2 — Load a bounded universe and inspect summary stats

```python
# Build a bounded universe dict from point-in-time index constituents.
START = "2025-06-02"
END = "2026-03-04"

details = data.index_details("S&P TSX 60", as_of=END)
symbols = [m["symbol"] for m in details["members"]][:15]
bars = {}
for s in symbols:
    try:
        bars[s] = data.bars(s, start=START, end=END, adjusted=True)
    except KeyError:
        pass

print("Loaded", len(bars), "symbols")
summary = {}
for s, df in bars.items():
    close = df["close"]
    summary[s] = float(close.iloc[-1] / close.iloc[0] - 1.0)
print(sorted(summary.items(), key=lambda kv: kv[1], reverse=True)[:5])
plot(bars[symbols[0]]["close"], title=f"{symbols[0]} close")
```

#### Example R3 — Train, evaluate and save a cross-sectional ML model

```python
# Notebook cell: Train -> Validation research; OOS stays hidden until freeze/OOS evaluation.
UNIVERSE = "S&P TSX 60"
TRAIN_START, TRAIN_END = "2025-06-02", "2026-03-04"
VAL_START, VAL_END = "2026-03-05", "2026-07-21"

members = data.index_members(UNIVERSE, as_of=VAL_END)
symbols = [s for s in members["symbol"].tolist()][:20]

bars = {}
for s in symbols:
    try:
        bars[s] = data.bars(s, start=TRAIN_START, end=VAL_END, adjusted=True)
    except KeyError:
        pass

panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print("Panel:", panel.shape, "Features:", ml.feature_columns(panel))

model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))
model.fit(panel, train_start=TRAIN_START, train_end=TRAIN_END)
train_metrics = model.evaluate(panel, start=TRAIN_START, end=TRAIN_END)
val_metrics = model.evaluate(panel, start=VAL_START, end=VAL_END)
print("Train:", train_metrics)
print("Validation:", val_metrics)
print("Val-end weights:", model.weights(panel, as_of=VAL_END, top_n=10, gross=1.0))

summary = ml.save_model(
    "tsx_momentum_ridge",
    model,
    description="Ridge on 5/21/63 features fitted on Train window",
    metrics=val_metrics,
)
print(summary["id"], summary["model_type"], summary["n_features"])
```

#### Example R4 — Load a saved model read-only and score a panel in Research

```python
# Notebook cell: list saved artifacts and load one read-only (by name or id).
saved = ml.list_models()
print([(m["name"], m["model_type"], m["n_features"]) for m in saved])

loaded = ml.load_model("tsx_momentum_ridge")
print("Model features:", loaded.feature_columns_)
print("Label column:", loaded.label_column)

END = "2026-07-21"
members = data.index_members("S&P TSX 60", as_of=END)
symbols = [s for s in members["symbol"].tolist()][:10]
bars = {}
for s in symbols:
    try:
        bars[s] = data.bars(s, start="2025-06-02", end=END, adjusted=True)
    except KeyError:
        pass
panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print(loaded.weights(panel, as_of=END, top_n=5, gross=1.0))

# loaded.fit(panel) raises RuntimeError: saved artifacts are read-only.
# To retrain, create a new ml.CrossSectionalModel(...) and call save_model(..., overwrite=True)
# (or use a new name) in a notebook.
```

---

## 3. Strategy Console runtime

### 3.1 Contract and snapshot

A strategy is Python source defining:

```python
def on_rebalance(snapshot):
    # snapshot.as_of: datetime.date (signal day N)
    # snapshot.bars: Mapping[str, pd.DataFrame] of history up to and including as_of
    return {"RY.ca": 0.5, "BMO.ca": 0.5}   # dict[str, float] target weights
```

- **Required callable:** `on_rebalance(snapshot)`. Missing/non-callable raises `StrategyRunError`
  ("Strategy code must define a function `on_rebalance(snapshot)`.").
- **Return type:** must be a `dict` (a `dict[str, float]` of target weights); returning anything
  else raises `StrategyRunError`. Omitted symbols are implicitly weight 0; `{}` is valid (100%
  cash / cash parking).
- **Weight semantics:** positive = long, negative = short. Weights do not have to sum to 1.
  `sum(abs(weights.values()))` is gross exposure; the accounting engine scales/clamps it to
  Settings `max_gross_leverage` and reserves the `min_cash_pct` free-cash floor. Accounting is
  always **whole shares** for equities and **integer contracts** for futures. Negative weights
  open shorts with restricted collateral (`short_collateral_ratio`, default 1.02) and borrow
  fees (`short_borrow_bps`).
- **Snapshot bars mapping:** in the accounting engine `snapshot.bars` is a lazy `Mapping`
  (`LazyBars`); it supports `.keys()`, `.values()`, `.items()`, `[symbol]`, `in`, `len()`. Each
  symbol's DataFrame is sliced on first access to rows up to and including `as_of` — no lookahead
  is possible. Treat returned frames as read-only; don't mutate them or persist references across
  calls.
- **Timing model:** signal computed from data through close of day **N** executes at day
  **N+1**'s close auction proxy; its first realized return starts at **N+1 → N+2**. On
  non-rebalance days the prior target weights carry forward unchanged (zero turnover/new cost).
  Weekly/monthly frequencies call `on_rebalance` only on the first trading day of each new
  week/month (`_rebalance_signal_days`).
- **`snapshot.bars[symbol]` columns (authoritative accounting path — Strategy Console, Portfolio
  & Layers, Risk & Optimization):**
  - Index: normalized `DatetimeIndex` of daily dates
  - **`open`, `high`, `low`, `close`** — CAPITAL-adjusted (split-continuous) signal prices
    (`adj_*` values when available; otherwise raw values)
  - **`volume`** — numeric volume (0-filled when missing at source)
  - **`dividend`** — cash dividend (0.0 filled)
  - **`split_factor`**, **`split_ratio`** — inferred split factor / alias ratio (1.0 when none)
  - Optional when available: **`adj_open`, `adj_high`, `adj_low`, `adj_close`** (CAPITAL-adjusted
    series), **`turnover`**, **`unadjusted_close`**, and for futures **`open_interest`**,
    **`delivery_month`**
  - Execution/accounting still uses raw prices internally; strategy code only sees the adjusted
    OHLC signal frame.
  - Column presence varies by asset class/vendor data. Check `"volume" in df.columns` etc.
- **`snapshot.bars[symbol]` columns (legacy fast engine — `/api/backtest/*`,
  `/api/portfolio/*`, `/api/risk/*`):**
  - Index name `Date`; **`open`, `high`, `low`, `close`** CAPITAL-adjusted, **`volume`**,
    **`turnover`**, **`unadjusted_close`**, **`dividend`**, **`split_ratio`**, optional
    **`open_interest`**
- **PIT index universe:** with `universe_index` set (default in Strategy Console), `snapshot.bars`
  keys are that day's actual point-in-time members; a name that leaves the index disappears from
  `snapshot.bars` (accounting engine sets `enforce_membership_eligibility=False`; the legacy API
  also accepts `enforce_membership_eligibility=True`, which keeps held departed names visible but
  clamps them to sell/cover-only). With fixed `symbols`, keys are those symbols (minus any that
  had no data).
- **No `data` object inside strategies:** `data.bars/search/index_members/...` are Research Lab
  notebook helpers only. Strategy code receives only `snapshot` and injected `pd`, `np`, `ml`.
- **Continuous futures aliases:** return a target weight keyed by a continuous Norgate alias
  such as `"&ES"` (and use fixed symbols `["&ES"]` for the strategy's universe). The accounting
  engine resolves the alias to dated Norgate contracts (contract list for the market parsed from
  the alias, e.g. `&ES` → `ES`), selects the `futures_contract_offset`-th eligible contract
  (`0` = front, `1` = next deferred, ...), and rolls it
  `futures_roll_days_before_expiry` calendar days before expiry/first-notice date, emitting a
  `futures_roll` event and transferring per-contract margin. Continuous aliases are signal-only
  and are not directly routable (`continuous_futures_not_tradable` if unresolved). Norgate
  instrument metadata supplies `point_value`, `tick_size`, `initial_margin`; futures orders use
  `MKT` in Live Paper.

### 3.2 Namespace, safe builtins and declarations

**Injected namespace:** `pd` (pandas), `np` (numpy), `ml` (`STRATEGY_ML_API`: same core ML API
as notebooks **without `save_model`**).

**Safe builtins (strategy sandbox):**

- Types: `bool`, `dict`, `float`, `int`, `list`, `set`, `str`, `tuple`, `frozenset`
- Functional: `abs`, `all`, `any`, `enumerate`, `filter`, `iter`, `len`, `map`, `max`, `min`,
  `next`, `range`, `reversed`, `round`, `sorted`, `sum`, `zip`
- Introspection: `getattr`, `hasattr`, `isinstance`, `issubclass`, `type`
- IO/errors: `print`, `Exception`, `ValueError`, `TypeError`, `KeyError`, `IndexError`,
  `AttributeError`, `ZeroDivisionError`, `RuntimeError`, `StopIteration`, `ArithmeticError`
- **Imports:** there is a restricted `__import__` shim that only allows module roots `numpy` and
  `pandas` (with `level == 0`) so lazy NumPy/Pandas internals work. Use injected `pd`/`np`; any
  other import (`os`, `sys`, `math`, `requests`, `numpy.random` helper modules not exposed, etc.)
  raises `ImportError`. No file I/O, `open`, `eval`, `exec`, or network access.

**Optional module-level declarations:**

| Declaration | Accepted values | Behavior |
|---|---|---|
| `WARMUP_DAYS` | non-negative `int` (not `bool`); invalid/missing → 0 | Calendar days of pre-start history to fetch. Effective lookback = `max(request lookback_days, WARMUP_DAYS, STRATEGY_SETTINGS warmup/lookback)`. If the data source lacks that much pre-start history, the effective start moves forward to `data_coverage_start + warmup_days`; if that is on/after `end`, the run errors. Accounting `diagnostics.warmup` reports `requested_start`, `effective_start`, `data_coverage_start`, `warmup_days`, `start_adjusted`. |
| `REBALANCE_FREQUENCY` | `"daily"`, `"weekly"`, `"monthly"`; invalid/missing → fall back to caller/Settings | Natural cadence of this strategy. In a single-strategy run it overrides Settings; in a multi-sleeve book each sleeve keeps its own cadence. Weekly/monthly call `on_rebalance` only on period-start decision days. |
| `PARAMS` | `dict` | Tunable defaults read **at call time** inside `on_rebalance`, e.g. `PARAMS["FAST"]`. Used by `param_walk_forward` which updates `PARAMS` in place per grid combination. |
| `PARAM_GRID` | non-empty `dict[str, list]` | Candidate values searched by `POST /api/backtest/param-walk-forward` (see §4). Interpreted as Cartesian product of the value lists. It does **not** automatically search during a normal Strategy Console run. |
| `RECOMMENDED_MARGIN_MODE` | `"institutional"` or `"reg_t"` | Purely informational; returned by legacy `/api/backtest/run` response as `recommended_margin_mode`. Never silently overrides an explicit cost model. |
| `STRATEGY_SETTINGS` | literal dict of allowed settings fields (parsed via `ast.literal_eval`) | Per-run Settings overrides without touching global Settings. Invalid/non-literal raises `StrategySettingsError` (a `ValueError`). |
| Top-level uppercase constants | e.g. `MAX_GROSS_LEVERAGE = 1.2`, `MIN_CASH_PCT = 0.05` | Shorthand equivalent to `STRATEGY_SETTINGS` entries when the uppercase name matches an allowed field/alias. |

**Allowed `STRATEGY_SETTINGS` fields (exact whitelist):**

`base_currency`, `aum`, `rebalance_frequency`, `min_cash_pct`, `max_gross_leverage`,
`max_participation_rate`, `adv_window`, `auction_spread_bps`, `slippage_bps`, `impact_bps`,
`commission_per_share`, `min_commission`, `commission_bps`, `futures_commission_per_contract`,
`min_price`, `min_adv_dollars`, `carry_residual`, `max_residual_calendar_days`,
`cash_parking_spread`, `financing_spread`, `fx_spread_bps`, `allow_margin`, `auto_repay_margin`,
`mer_annual`, `default_policy_rate`, `policy_rate_symbols`, `fx_symbols`,
`delisting_grace_sessions`, `delisting_haircut_bps`, `norgate_max_workers`,
`short_collateral_ratio`, `short_borrow_bps`, `cash_sweep_enabled`, `futures_contract_offset`,
`futures_roll_days_before_expiry`.

**Aliases accepted in overrides:** `margin_spread`→`financing_spread`,
`initial_capital`/`capital`→`aum`, `leverage`/`gross_leverage`/`max_leverage`→`max_gross_leverage`,
`min_cash`/`cash_floor`→`min_cash_pct`, `frequency`→`rebalance_frequency`. Timing keys:
`warmup`/`warmup_days` (non-negative int), `lookback_days` (non-negative int). Tax fields,
agent provider fields, secrets, and Reg-T internals are **not** overridable from strategy code.

**Single-sleeve vs multi-sleeve override scope:** for a single-strategy run (or a one-sleeve book)
the full allowed `STRATEGY_SETTINGS` overlay applies to that run only. In a multi-sleeve book,
book-level execution/cash settings stay global Settings; each sleeve still controls its own
`REBALANCE_FREQUENCY` and warmup/lookback declared in code (and the service records applied
overrides in `diagnostics.strategy_settings_overrides`).

### 3.3 Strategy examples

All examples below are copy-pasteable into Strategy Console (or saved as library strategies).
They use only `pd`, `np`, `ml` and the safe builtins listed above.

#### Example S1 — Equal-weight point-in-time index portfolio (monthly beta core)

Use universe **Point-in-time index universe** (e.g. `S&P TSX 60`) or load the seeded
**Beta Core — Index Equal Weight** example. Mark as Beta fund when it is the project's single
beta layer.

```python
# Equal-weight whatever names are in the point-in-time universe today.
WARMUP_DAYS = 0
REBALANCE_FREQUENCY = "monthly"

def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
```

#### Example S2 — Cross-sectional momentum (3-month, long top-N, numpy)

```python
# Hold the top-N names by trailing 3-month price momentum.
WARMUP_DAYS = 150
REBALANCE_FREQUENCY = "monthly"

LOOKBACK = 63
TOP_N = 10

def on_rebalance(snapshot):
    scores = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        base = close[-LOOKBACK - 1]
        if base <= 0:
            continue
        scores[sym] = float(close[-1] / base - 1.0)

    picked = sorted(scores, key=lambda s: scores[s], reverse=True)[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}
```

#### Example S3 — Short-term mean reversion (5-day reversal, weekly)

```python
# Buy the worst recent 5-day performers, equal-weight top-N losers.
WARMUP_DAYS = 30
REBALANCE_FREQUENCY = "weekly"

LOOKBACK = 5
TOP_N = 10

def on_rebalance(snapshot):
    scores = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        base = close[-LOOKBACK - 1]
        if base <= 0:
            continue
        scores[sym] = float(close[-1] / base - 1.0)

    picked = sorted(scores, key=lambda s: scores[s])[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}
```

#### Example S4 — Dollar-neutral long/short low volatility

Exercises shorts, collateral/borrow accounting, and whole-share rounding. A 0.5/0.5 leg split
targets dollar-neutral gross 1.0x before the engine's cash-floor/leverage scaling.

```python
# Long lowest-vol names, short highest-vol names (dollar-neutral, 50% gross per leg).
WARMUP_DAYS = 110
REBALANCE_FREQUENCY = "monthly"
RECOMMENDED_MARGIN_MODE = "reg_t"

LOOKBACK = 60
TOP_N = 5

def on_rebalance(snapshot):
    vols = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        window = close[-(LOOKBACK + 1):]
        prev = window[:-1]
        if (prev <= 0).any():
            continue
        returns = window[1:] / prev - 1.0
        returns = returns[~np.isnan(returns)]
        if len(returns) < 2:
            continue
        vols[sym] = float(np.std(returns, ddof=1))

    ordered = sorted(vols, key=lambda s: vols[s])
    if len(ordered) < TOP_N * 2:
        return {}
    longs = ordered[:TOP_N]
    shorts = ordered[-TOP_N:]
    book = {}
    for s in longs:
        book[s] = 0.5 / TOP_N
    for s in shorts:
        book[s] = -0.5 / TOP_N
    return book
```

#### Example S5 — Load a saved ML model read-only in a strategy

Train and save the model in Research Lab first (Example R3). The saved artifact carries its
ordered feature spec and coefficients; `ml.load_model(...)` returns a read-only model (calling
`.fit(...)` raises `RuntimeError`). Keep the feature windows / `include_volume` consistent with
how the artifact was trained.

```python
# Strategy Console: score the current cross-section with a frozen notebook-trained model.
MODEL_NAME = "tsx_momentum_ridge"
WARMUP_DAYS = 560
REBALANCE_FREQUENCY = "monthly"
MAX_HISTORY = 360
TOP_N = 10

def on_rebalance(snapshot):
    bars = {}
    for sym, df in snapshot.bars.items():
        if df is None or len(df) < 130:
            continue
        cols = ["close", "volume"] if "volume" in df.columns else ["close"]
        bars[sym] = df[cols].iloc[-MAX_HISTORY:]
    if len(bars) < 2:
        return {}

    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
    if panel.empty:
        return {}
    try:
        model = ml.load_model(MODEL_NAME)
    except KeyError:
        return {}
    return model.weights(panel, as_of=snapshot.as_of, top_n=TOP_N, gross=1.0)
```

#### Example S6 — Continuous futures `&ES` trend with roll configuration

In Strategy Console choose **Fixed symbols (advanced / custom)** and enter `&ES` (the Norgate
continuous S&P 500 futures alias). The accounting engine resolves the actual dated contract for
execution and rolls it using Settings (or per-strategy overrides). Continuous aliases are
signal-only; point value, tick size and margin come from Norgate metadata.

```python
# Trade continuous &ES via a 200-day trend filter; engine picks/rolls the dated contract.
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
STRATEGY_SETTINGS = {
    "futures_contract_offset": 0,          # 0 = front, 1 = next deferred, ...
    "futures_roll_days_before_expiry": 5,  # calendar days before expiry/first notice
}
MA_WINDOW = 200

def on_rebalance(snapshot):
    if "&ES" not in snapshot.bars:
        return {}
    bars = snapshot.bars["&ES"]
    if bars is None or len(bars) < MA_WINDOW:
        return {}
    close = bars["close"].to_numpy(dtype=float)
    window = close[-MA_WINDOW:]
    if window[-1] > window.mean():
        return {"&ES": 0.25}     # target weight on the continuous alias
    return {}
```

#### Example S7 — Parameter grid + defaults for walk-forward search

`PARAMS` must be read inside `on_rebalance` at call time (not copied to a module constant), so
parameter overrides from `/api/backtest/param-walk-forward` take effect. `PARAM_GRID` is only
used by that endpoint; a normal backtest uses `PARAMS` defaults. `train_window_days` and
`test_window_days` on the endpoint are counts of trading-day rows.

```python
# Walk-forward-ready strategy: /api/backtest/param-walk-forward searches PARAM_GRID.
WARMUP_DAYS = 160
REBALANCE_FREQUENCY = "monthly"

PARAMS = {"FAST": 20, "SLOW": 60, "TOP_N": 10}
PARAM_GRID = {
    "FAST": [10, 20],
    "SLOW": [50, 60],
    "TOP_N": [5, 10],
}

def on_rebalance(snapshot):
    fast = PARAMS["FAST"]
    slow = PARAMS["SLOW"]
    top_n = PARAMS["TOP_N"]

    scores = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < slow + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        slow_ma = float(close[-slow:].mean())
        if slow_ma <= 0:
            continue
        fast_ma = float(close[-fast:].mean())
        scores[sym] = fast_ma / slow_ma - 1.0

    picked = sorted(scores, key=lambda s: scores[s], reverse=True)[:top_n]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}
```

#### Example S8 — Liquidity-filtered equal weight with per-run setting overrides

Settings already apply min price / min ADV / ADV participation filters to opening orders; this
example also screens in code and demonstrates literal `STRATEGY_SETTINGS` overrides.

```python
# Monthly equal weight skipping low-price / low-ADV names; optional per-run Settings overrides.
WARMUP_DAYS = 45
REBALANCE_FREQUENCY = "monthly"

STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.0,
    "min_cash_pct": 0.05,
    "max_participation_rate": 0.02,
    "min_price": 2.0,
    "min_adv_dollars": 2_000_000.0,
}

MIN_PRICE = 2.0
MIN_ADV_DOLLARS = 2_000_000.0

def on_rebalance(snapshot):
    picked = []
    for sym, bars in snapshot.bars.items():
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
    return {sym: weight for sym in picked}
```

---

## 4. Optimization & risk operations

### 4.1 Where optimization runs in the UI

The **Risk & Optimization** page (`/risk`) currently exposes a single objective:

- Select a **saved portfolio** (the project-linked portfolio is preferred).
- Pick **Start** / **End** and an **Evaluation window** (Train / Validation; OOS is disabled in
  this page).
- Enter **Target tracking error (%) — ex-ante** (default 10%).
- Click **Optimize & Run**, which posts to `POST /api/accounting/optimize/start` with:

```json
{
  "sleeves": [{"name": "Alpha Momentum", "code": "...", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.6}],
  "start": "2026-03-05",
  "end": "2026-07-21",
  "optimize_mode": "target_te",
  "target_tracking_error": 0.10,
  "project_id": "<project-id-or-null>",
  "split_stage": "validation"
}
```

- Per-sleeve returns come from the **ledger-backed accounting engine** on the full trading-day
  calendar (signal day T → T+1 close execution), then the optimized blend is re-simulated through
  the same engine and shown in the normal accounting result panel (Summary / Daily Holdings /
  Events / Ledger / Trades + exports).
- **Current accounting optimizer behavior (working tree):** sleeve allocations are re-estimated
  **walk-forward** at `allocation_rebalance_frequency` (request field, default `"monthly"`,
  accepts `"daily"`/`"weekly"`/`"monthly"`). The first decision seeds from the input sleeve
  weights clipped to bounds and gross cap; each decision uses only sleeve return history
  strictly before the decision date (minimum 5 observations before solving; otherwise keeps prior
  weights). Weights execute at T+1 close (no lookahead).
  - `optimize_mode="target_te"` (default): maximizes expected return subject to forecasted
    ex-ante tracking error ≤ `target_tracking_error`, using a daily Ledoit-Wolf shrinkage
    covariance on sleeve returns + the common index total-return benchmark when all sleeves share
    an index universe (`te_basis="benchmark_tracking_error"`, `benchmark_symbol`); otherwise
    falls back to total-volatility budgeting (`te_basis="portfolio_volatility"`).
  - `optimize_mode="risk_aversion"`: mean-variance objective `mu·w − risk_aversion·w'Σw` on the
    annualized sample covariance (legacy mode; default `risk_aversion=5.0`).
  - `bounds`: optional `{sleeve_name: [min_weight, max_weight]}`; default `[0.0, 1.0]`.
  - Budget/cap/floor defaults (`max_gross_leverage`, `min_cash_pct`) come from Settings.
- **Interpreting the result:** the summary's sleeve table shows final weights; the accounting
  `diagnostics.optimization` object contains `optimize_mode`, `execution_timing`,
  `solved_sleeve_weights` (final), `initial_sleeve_weights`, `average_sleeve_weights`,
  `final_sleeve_weights`, `rebalance_count`, `allocation_rebalance_frequency`,
  `dynamic_allocation`, `weight_history` (per decision: `decision_date`, `execution_date`,
  `weights`, `weight_changes`, `ex_ante_tracking_error`, `target_tracking_error`, `te_basis`,
  `expected_return_annualized`, `expected_volatility_annualized`, `estimation_start`,
  `estimation_end`, `estimation_observations`, `benchmark_symbol`, `reason` in
  `initial_weights`/`solved`/`fallback_previous_weights`), `target_tracking_error`,
  `ex_ante_tracking_error` (latest), `ex_ante_tracking_error_avg`,
  `ex_ante_tracking_error_max`, `te_basis`, `benchmark_symbol`, `estimation_start`,
  `estimation_end`, `ex_post_tracking_error`, `ex_post_benchmark_symbol`, and `sleeve_metrics`
  (per sleeve: `final_nav`, `total_return`, `annualized_return`, `annualized_vol`, `sharpe`,
  `information_ratio`, `active_return_annualized`, `active_risk_annualized`, `weight_latest`,
  `weight_average`, `weight_min`, `weight_max`, `information_coefficient`, `breadth`,
  `effective_breadth`, `implied_information_ratio`). Compare target/ex-ante TE with realized
  ex-post TE from the benchmark comparison to see whether the ex-ante budget held.
- **Project lock:** frozen/deployed projects are read-only; Risk & Optimization offers the one-time OOS Optimization after freeze only when a Validation optimization run was recorded (otherwise fixed-layer Portfolio OOS remains available) and locks permanently once OOS is recorded. While building,
  `project_id` + `split_stage` (`train`/`validation`) is accepted. The backend records the latest
  completed Validation optimization on the project (`validation_optimization_run_id`) and, for
  an optimize OOS request on a frozen project, requires that record (plus the linked layered
  portfolio match and `oos_evaluated == false`); the fixed-layers one-time OOS path in Portfolio
  & Layers needs no Validation optimization record. OOS rules are enforced server-side either
  way.

### 4.2 Accounting optimizer API reference

`POST /api/accounting/optimize` and `POST /api/accounting/optimize/start` (background job; poll
`GET /api/accounting/jobs/{job_id}`). Request (`OptimizeRequest`):

| Field | Type / default | Notes |
|---|---|---|
| `name` | `str \| None = None` | Optional run name |
| `sleeves` | `list[SleeveInput]` required | Each: `name` (default `"Sleeve"`), `code`, exactly one of `symbols` / `universe_index`, `weight` (default 1.0, capital allocation input weight) |
| `start`, `end` | ISO dates required | `start < end` |
| `lookback_days` | `int = 0`, 0–3650 | Extra warmup calendar days |
| `rebalance_frequency` | `str \| None` | `daily`/`weekly`/`monthly` or omit → Settings/strategy declaration |
| `project_id`, `split_stage` | optional | Enforce project split window/OOS lifecycle (`split_stage` requires `project_id`) |
| `optimize_mode` | `"target_te"` default; also `"risk_aversion"` | Validated to those two values in the accounting API |
| `risk_aversion` | `float = 5.0`, `> 0` | Used when `optimize_mode="risk_aversion"` |
| `target_tracking_error` | `float = 0.10`, `> 0` and `<= 2.0` | Annualized ex-ante target TE used in `target_te` mode |
| `bounds` | `dict[str, list[float]] = {}` | Optional `{sleeve_name: [min, max]}` |
| `allocation_rebalance_frequency` | `"monthly"` default | `daily`/`weekly`/`monthly` cadence for ex-ante allocation re-solving |

Response is the standard `AccountingBacktestResponse` (`ok`, `error`, `run_id`, `nav`,
`returns`, `cost_totals`, `summary`, `fills`, `rejected`, `events`, `exposure`,
`cash_by_currency`, `trial_balance`, `accounting_identity`, `pnl_attribution`, `diagnostics`,
`benchmark`), with `diagnostics.optimization` populated as described above. Export the result
via `GET /api/accounting/runs/{run_id}/export?format=csv|excel|pdf&template=board_review|ic_pack|fact_sheet`.

### 4.3 Legacy fast-engine risk optimizer & research endpoints

These endpoints remain available for research/API/MCP use; they run the legacy vectorised engine
(not the ledger accounting engine) and expose modes not shown in the current Risk & Optimization
UI.

**`POST /api/risk/optimize`** (and `/optimize/start` + `GET /optimize/{job_id}`; report exports
`POST /api/risk/optimize/report/pdf` and `/excel`). Request (`OptimizeRequest`):

| Field | Default | Notes |
|---|---|---|
| `sleeves` | required | Each: `name`, `code`, `symbols`/`universe_index`, `lookback_days=0`, `enforce_membership_eligibility=False`, `min_weight=0.0`, `max_weight=1.0`, `layer_type="alpha"`, `allow_revolver=True` |
| `benchmark_symbol`, `start`, `end` | required | Legacy engine dates/benchmark |
| `max_gross_leverage` | `1.0` | `> 0` and `<= 20` |
| `optimize_mode` | `"risk_aversion"` | One of `risk_aversion`, `risk_budget`, `volatility_target`, `min_variance`, `custom`, `treynor_black` |
| `risk_aversion` | `3.0` | `> 0`; used by `risk_aversion` (and resampling) |
| `target_tracking_error` | `None` | `> 0`; used by `risk_budget` and `treynor_black` (defaults to 0.10 if unset in solver call) |
| `target_volatility` | `None` | `> 0`; used by `volatility_target` (defaults 0.10 if unset) |
| `weighting_code` | `None` | Required when `optimize_mode="custom"` |
| `cost_model` | `None` | Optional `CostModel` override; defaults from Settings |
| `compare_benchmark_symbols` | `[]` | Extra benchmark symbols for comparison metrics |
| `factor_proxies` | `None` | For `treynor_black`: `{symbol: factor_name}` basket; defaults to `DEFAULT_FACTOR_PROXIES` |
| `run_resampling`, `n_resamples` | `False`, `300` | Michaud bootstrap resampling robustness diagnostic |
| `parallel_sleeves` | `False` | Accepted for compatibility; multi-sleeve runs may use process parallelism internally |
| `covariance_model` | `"shrinkage"` | `"shrinkage"` (Ledoit-Wolf) or `"pca_factor"` (PCA statistical factor model) |
| `n_factors` | `None` | PCA factor count when `covariance_model="pca_factor"`; default `max(1, min(n-1, 3))` |
| `min_cash_pct` | `0.0` | Cash floor applied to chosen allocation after solving |
| `whole_shares` | `False` | Enables whole-share share accounting (required for `tax_model.enabled`) |
| `tax_model` | `None` | Optional `TaxModel`; only takes effect with `whole_shares=True` |

**Optimization modes (legacy `/api/risk/optimize` and `engine/weighting.py::solve_sleeve_weights`):**

| `optimize_mode` | Objective / solver | Risk model | Notes |
|---|---|---|---|
| `risk_aversion` | `mean_variance_weights`: maximize `mu·w − risk_aversion·w'Σw` s.t. bounds + gross cap | Sample covariance | Lower `risk_aversion` chases return; higher pulls toward min-variance |
| `risk_budget` | `risk_budgeted_weights(mu, ex_ante_cov, bounds, max_gross, target_tracking_error)` — maximize expected return subject to annualized forecasted risk budget | Ledoit-Wolf shrinkage covariance | Called without a benchmark name in `solve_sleeve_weights`, so the constraint is total portfolio volatility vs. cash (not benchmark-relative TE) |
| `volatility_target` | `risk_budgeted_weights(mu, sample_cov, bounds, max_gross, target_volatility)` | Raw sample covariance | Same mechanics with an absolute annualized volatility dial |
| `min_variance` | `min_variance_weights`: minimize `w'Σw` with equality `sum(w) == max_gross_leverage` and bounds | Sample covariance | Fully-invested minimum-variance portfolio |
| `custom` | Compile `weighting_code`, call `compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage) -> dict[str, float]` | Whatever the script uses | Final weights are still scaled by `min_cash_pct`/`max_gross_leverage` after solving |
| `treynor_black` | Regress sleeve returns on market (benchmark) + style proxies; compute factor-adjusted alpha and residual covariance; solve active weights maximizing alpha s.t. residual TE ≤ `target_tracking_error`; assign beta-layer sleeve weight from `core_allocation = 1 − Σ w_k β_k` (clipped to bounds) | Residual shrinkage covariance | Supports at most one `layer_type="beta"` sleeve; needs at least one non-beta sleeve; not supported by `/risk/walk-forward` |

**Response (`OptimizeResponse`) key fields:** `ok`, `error`, `mode`, `weights`,
`expected_return_annualized`, `volatility_annualized`, `ex_ante_tracking_error_annualized`,
`ex_ante_var_95`, `covariance_model_used`, `pca_explained_variance_ratio`,
`exposure_scaled_net_metrics`, `transfer_coefficient`, `sleeve_fundamental_law`
(`{sleeve: {information_coefficient, breadth, effective_breadth, implied_information_ratio}}`),
`series`, `gross_metrics`, `net_metrics`, `cost_totals`, `leverage_series`,
`margin_ledger_series`, `frontier` (`[{risk_aversion, expected_return_annualized,
volatility_annualized}]`), `additional_benchmarks`, `stress_tests`
(`[{scenario, kind, magnitude, projected_loss_pct, detail}]`), `resampled_weights`
(`[{sleeve, point_estimate, resampled_mean, resampled_std}]`), `treynor_black`
(`[{sleeve, alpha_annualized, market_beta, active_weight}]`), `treynor_black_core_weight`,
`tax_summary`, `realized_gains`, `fills`.

**`POST /api/risk/walk-forward`** (sleeve-weight walk-forward): request fields
`sleeves, benchmark_symbol, start, end, max_gross_leverage=1.0, optimize_mode="risk_aversion",
risk_aversion=3.0, target_tracking_error=None, target_volatility=None, weighting_code=None,
train_window_days=126, test_window_days=21, parallel_sleeves=False`. Re-solves weights on each
non-overlapping train window and applies them fixed to the following unseen test window; response
`{ok, segments: [{train_start, train_end, test_start, test_end, weights, sharpe,
active_return_annualized}], series: [{date, out_of_sample_cum_return, benchmark_cum_return}],
out_of_sample_metrics, error}`. `treynor_black` is rejected here; `custom` requires
`weighting_code`.

**`POST /api/backtest/param-walk-forward`** (and `/start`, poll
`GET /api/backtest/param-walk-forward/{job_id}`): searches one strategy's declared `PARAM_GRID`
on rolling train/test windows using the legacy engine. Request extends `SleeveRunMixin`
(`symbols`|`universe_index`, `code`, `lookback_days=0`, `enforce_membership_eligibility=False`)
with `benchmark_symbol`, `start`, `end`, `train_window_days=126`, `test_window_days=21`.
Response `{ok, param_grid, segments: [{train_start, train_end, test_start, test_end, params,
in_sample_sharpe, out_of_sample_sharpe, out_of_sample_active_return_annualized}], series,
out_of_sample_metrics, error}`. Raises/errors if code has no `PARAM_GRID`.

**Custom weighting script (`weighting_code`) namespace:** compiled with the same safe builtins as
strategy code plus injected `pd`, `np`, and built-in optimizer functions
`mean_variance_weights`, `min_variance_weights`, `risk_budgeted_weights`, `portfolio_stats` (no
`import` statements; use injected names). It must define
`compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage) -> dict[str, float]`
returning sleeve name → weight. Example:

```python
# weighting_code for POST /api/risk/optimize with optimize_mode="custom"
# mu: sleeve -> daily mean return (Series); cov: sleeve x sleeve covariance DataFrame;
# sleeve_returns: date x sleeve daily gross returns; bounds: {sleeve: (min, max)};
# max_gross_leverage: float. Safe builtins are the strategy builtins; pd/np are injected.
def compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage):
    w_rb = risk_budgeted_weights(
        mu, cov, bounds, max_gross_leverage, 0.05
    )
    w_mv = min_variance_weights(cov, bounds, max_gross_leverage)
    out = {}
    for name in mu.index:
        out[str(name)] = float(0.5 * float(w_rb[name]) + 0.5 * float(w_mv[name]))
    return out
```

### 4.4 Analytics helpers reference (legacy engine + shared modules)

| Module / function | Signature | Purpose / use |
|---|---|---|
| `analytics.optimizer.mean_variance_weights` | `(mu: pd.Series, cov: pd.DataFrame, bounds: dict[str, tuple[float, float]], max_gross_leverage: float, risk_aversion: float, full_investment: bool = False) -> pd.Series` | Mean-variance solve; optional full-investment equality for frontier |
| `analytics.optimizer.min_variance_weights` | `(cov, bounds, max_gross_leverage=1.0) -> pd.Series` | Minimum-variance full-investment solve |
| `analytics.optimizer.risk_budgeted_weights` | `(mu, ex_ante_cov, bounds, max_gross_leverage, target_tracking_error, *, benchmark_name: str \| None = None) -> pd.Series` | Max expected return s.t. annualized risk budget; benchmark-relative when `benchmark_name` is supplied and joint covariance includes it, else total-volatility budget |
| `analytics.optimizer.active_tracking_error_annualized` | `(weights, ex_ante_cov, *, benchmark_name=None, periods_per_year=252) -> float` | Annualized forecast TE; subtracts benchmark when `benchmark_name` supplied |
| `analytics.optimizer.portfolio_stats` | `(weights, mu, cov) -> tuple[float, float]` | Expected return and volatility from weight/mu/cov |
| `analytics.optimizer.efficient_frontier` | `(mu, cov, bounds, max_gross_leverage, n_points=12) -> list[dict]` | Sweeps `risk_aversion` on full-investment constraint to trace frontier |
| `analytics.optimizer.resampled_frontier` | `(returns_frame, bounds, max_gross_leverage, risk_aversion, n_resamples=500, seed=None) -> tuple[pd.Series, pd.Series]` | Michaud bootstrap resampling; returns `(mean_weights, weight_std)` |
| `analytics.ex_ante.shrinkage_covariance` | `(returns: pd.DataFrame) -> pd.DataFrame` | Ledoit-Wolf shrinkage covariance (needs T ≥ 2, no all-constant columns) |
| `analytics.ex_ante.forecast_tracking_error` | `(active_weights, covariance, periods_per_year=252) -> float` | Forecast annualized tracking error of active weights |
| `analytics.ex_ante.forecast_var` / `forecast_cvar` | `(weights, covariance, confidence=0.95) -> float` | Parametric normal daily VaR / CVaR (positive fraction-of-NAV loss) |
| `analytics.factor_model.fit_pca_factors` / `pca_factor_covariance` | `fit_pca_factors(returns_frame, n_factors) -> PCAFactorModel`; `pca_factor_covariance(model) -> pd.DataFrame` | PCA statistical factor covariance (`n_factors < min(T, N)`) |
| `analytics.treynor_black.factor_adjusted_alpha` / `residual_covariance` / `optimal_active_weights` / `core_allocation` | `(sleeve_returns, factor_returns) -> (alpha, betas, residuals)`; `residual_covariance(residuals)`; `optimal_active_weights(alpha, residual_cov, bounds, max_gross_leverage, target_tracking_error)`; `core_allocation(active_weights, market_betas)` | Generalized multi-sleeve Treynor-Black active/passive combination |
| `analytics.walk_forward.walk_forward_optimize` | `(returns_frame, benchmark_returns, mode, bounds, max_gross_leverage, train_window_days, test_window_days, *, risk_aversion=3.0, target_tracking_error=0.10, target_volatility=0.10, weighting_code=None, risk_free=0.0) -> WalkForwardResult` | Rolling sleeve-weight walk-forward (`out_of_sample_returns`, `segments`) |
| `analytics.param_walk_forward.param_grid_walk_forward` | `(code, feed, benchmark_symbol, start, end, train_window_days, test_window_days, *, symbols=None, universe_index=None, lookback_days=0, enforce_membership_eligibility=False, rebalance_frequency="daily", risk_free=0.0, progress_cb=None) -> ParamWalkForwardResult` | Rolling per-strategy `PARAM_GRID` search; requires `PARAM_GRID` and `PARAMS` read at call time |
| `analytics.fundamental_law.*` | `information_coefficient(weights_history, forward_returns, periods_per_year=252)`, `breadth(weights_history, periods_per_year=252)`, `effective_breadth(weights_history, periods_per_year=252)`, `transfer_coefficient(unconstrained_weights, constrained_weights)`, `fundamental_law_ir(ic, br, tc=1.0)` | Grinold-Kahn diagnostics: IC × √breadth × TC; `breadth` counts active positions annualized by trading days; `effective_breadth` discounts serial correlation |
| `analytics.crowding.factor_correlations` | `(feed, returns, proxies=None, rolling_window=63) -> list[dict]` (`{symbol, factor_name, correlation, rolling_correlation: [{date, value}]}`) | Crowding/style check vs default ETFs `MTUM` (Momentum), `VLUE` (Value), `QUAL` (Quality), `USMV` (Low Volatility), `IWM` (Size) |
| `analytics.stress_testing.built_in_scenarios` / `run_stress_tests` / `apply_scenario` | `built_in_scenarios() -> list[StressScenario]`; `run_stress_tests(weights, covariance, gross_leverage=1.0, scenarios=None) -> list[dict]` | Built-in parametric scenarios: `Rate +100bp`, `Equity -20%`, `Equity -30%`, `Vol spike to 40%`; returns `{scenario, kind, magnitude, projected_loss_pct, detail}` |
| `analytics.taxes.TaxModel` / `compute_tax_summary` | `TaxModel(enabled=False, short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.37, wash_sale_enabled=True, additional_rate=0.0)`; `compute_tax_summary(realized_gains, dividend_income, tax_model, starting_aum, ending_nav) -> dict` | US federal tax-lot estimate on legacy whole-share runs; returns realized gains, wash-sale disallowed total, dividend income, tax owed, tax by year, after-tax NAV/return. **Not** modeled by the accounting engine. |
| `analytics.liquidity.days_to_liquidate` | `(weights, nav, bars_by_symbol, participation_rate=0.03, adv_window=30) -> dict[str, float \| None]` | Days to liquidate each nonzero position at capped participation of trailing ADV; `None` when volume/price unavailable |
| `analytics.attribution.brinson_fachler` / `brinson_fachler_over_time` / `sector_exposure_over_time` | `brinson_fachler(portfolio_weights, benchmark_weights, symbol_returns, sector_map)`; over-time variant; `sector_exposure_over_time(weights_history, sector_map)` | Sector allocation/selection/interaction attribution and style-drift exposure; index benchmark weights approximated equal-weight across PIT constituents |
| `analytics.costs.CostModel` / `ZERO_COST` | Pydantic model with `aum`, `commission_bps`, `slippage_bps`, `mer_annual`, `financing_base_rate`, `financing_spread`, `collateral_haircut`, `short_borrow_bps`, `short_borrow_bps_overrides`, `use_historical_financing_rate`, `margin_mode`, `allow_revolver`, Reg-T rates | Optional per-run override on legacy `/backtest`, `/portfolio`, `/risk` requests; defaults from Settings |
| `engine.weighting.compile_compute_weights` / `run_compute_weights` | `compile_compute_weights(code)`; `run_compute_weights(code, mu, cov, sleeve_returns, bounds, max_gross_leverage) -> pd.Series` | Compile/run custom weighting script under strategy-safe builtins |
| `api.schemas`-attached legacy diagnostics | `compute_factor_correlations`, `compute_liquidity`, `compute_sector_attribution`, `compute_sector_exposure_over_time`, `compute_benchmark_comparisons` | Populate legacy `/backtest/run` extras: `factor_correlations` (crowding), `liquidity`, `sector_attribution`, `sector_exposure_over_time`, `additional_benchmarks` |

**Which responses surface which diagnostics:**

- Legacy `/api/backtest/run`: `gross_metrics`, `net_metrics`, `exposure_scaled_net_metrics`,
  `cost_totals`, `leverage_series`, `margin_ledger_series`, `additional_benchmarks`,
  `sector_attribution`, `sector_exposure_over_time`, `liquidity`, `factor_correlations`,
  `tax_summary` / `realized_gains` / `fills` (with `whole_shares=True`), `recommended_margin_mode`,
  `diagnostics`.
- Legacy `/api/portfolio/backtest` / `start`: blend/sleeve returns, `capital_allocation_leverage`,
  `gross_metrics`, `net_metrics`, `exposure_scaled_net_metrics`, `cost_totals`,
  `leverage_series`, `margin_ledger_series`, `additional_benchmarks`, `tax_summary` /
  `realized_gains` / `fills` with `whole_shares=True`, `diagnostics`.
- Legacy `/api/risk/optimize`: all `OptimizeResponse` fields in §4.3 (including frontier,
  stress tests, fundamental-law diagnostics, transfer coefficient, resampling, Treynor-Black,
  taxes with `whole_shares=True`). `run_resampling=True` adds `resampled_weights`.
- Accounting `/api/accounting/*`: ledger run result (`nav`, `returns`, `summary`, `fills`,
  `rejected`, `events`, `exposure`, `cash_by_currency`, `trial_balance`, `accounting_identity`,
  `pnl_attribution`, `diagnostics`, `benchmark`); optimize adds `diagnostics.optimization`;
  portfolio has `diagnostics.portfolio`; series/individual backtest has `diagnostics.warmup`,
  `diagnostics.strategy_runner`, `diagnostics.execution_capacity`, `diagnostics.futures_rolls`,
  `diagnostics.strategy_settings_overrides`, index benchmark comparison.

### 4.5 Example API requests for optimization

**Accounting optimizer (Validation stage of a building project):**

```http
POST /api/accounting/optimize
Content-Type: application/json

{
  "name": "Layered portfolio validation optimization",
  "sleeves": [
    {
      "name": "Alpha Momentum",
      "code": "def on_rebalance(snapshot):\n    ...",
      "symbols": null,
      "universe_index": "S&P TSX 60",
      "weight": 0.6
    },
    {
      "name": "Beta Core",
      "code": "def on_rebalance(snapshot):\n    ...",
      "symbols": null,
      "universe_index": "S&P TSX 60",
      "weight": 0.4
    }
  ],
  "start": "2026-03-05",
  "end": "2026-07-21",
  "optimize_mode": "target_te",
  "target_tracking_error": 0.05,
  "allocation_rebalance_frequency": "monthly",
  "bounds": {
    "Alpha Momentum": [0.0, 0.8],
    "Beta Core": [0.2, 1.0]
  },
  "project_id": "<project-id>",
  "split_stage": "validation"
}
```

- Replace `"code": ...` placeholders with actual strategy source; sleeve names/bounds must match
  the keys you reference in `bounds`.
- In the UI the same request is sent to `/api/accounting/optimize/start` and polled via
  `/api/accounting/jobs/{job_id}`.
- Read `diagnostics.optimization.target_tracking_error`, `.ex_ante_tracking_error`, `.te_basis`,
  `.ex_post_tracking_error`, `.weight_history`, and `.sleeve_metrics`; download exports from
  `/api/accounting/runs/{run_id}/export`.

**Legacy risk optimizer (e.g., risk-budget mode + resampling + stress tests):**

```http
POST /api/risk/optimize
Content-Type: application/json

{
  "sleeves": [
    {"name": "Alpha Momentum", "code": "def on_rebalance(snapshot):\n    ...", "symbols": null, "universe_index": "S&P TSX 60", "min_weight": 0.0, "max_weight": 1.0, "layer_type": "alpha"},
    {"name": "Beta Core", "code": "def on_rebalance(snapshot):\n    ...", "symbols": null, "universe_index": "S&P TSX 60", "min_weight": 0.0, "max_weight": 1.0, "layer_type": "beta"}
  ],
  "benchmark_symbol": "SPY",
  "start": "2025-06-02",
  "end": "2026-03-04",
  "max_gross_leverage": 1.0,
  "optimize_mode": "risk_budget",
  "target_tracking_error": 0.05,
  "covariance_model": "shrinkage",
  "run_resampling": true,
  "n_resamples": 200,
  "compare_benchmark_symbols": ["QQQ"]
}
```

- Response `weights` are sleeve allocations; `stress_tests`, `sleeve_fundamental_law`,
  `transfer_coefficient`, `resampled_weights`, `frontier`, `gross_metrics`/`net_metrics` help
  interpret robustness; `covariance_model_used` reports `shrinkage` or `pca_factor`.

---

## 5. Accounting, settings, exports & MCP tools

### 5.1 Accounting REST endpoints and result fields

| Endpoint | Purpose / key request fields |
|---|---|
| `POST /api/accounting/backtest/run` / `/backtest/start` | Single-strategy ledger backtest: `code`, exactly one of `symbols`/`universe_index`, `start`, `end`, optional `name`, `lookback_days` (0–3650), `rebalance_frequency`, `project_id`, `split_stage` (`train`/`validation`/`oos`) |
| `POST /api/accounting/portfolio/run` / `/portfolio/start` | Multi-sleeve ledger blend: `sleeves: [{name, code, symbols\|universe_index, weight}]`, `start`, `end`, optional `name`, `lookback_days`, `rebalance_frequency`, `project_id`, `split_stage` |
| `POST /api/accounting/optimize` / `/optimize/start` | Ledger sleeve optimization; see §4.2 |
| `GET /api/accounting/jobs/{job_id}` | Background job: `{status, completed, total, phase, result, error}` |
| `GET /api/accounting/runs/{run_id}` | Latest stored result + request/settings snapshot; only latest run retained; new successful run replaces artifacts |
| `GET /api/accounting/runs/{run_id}/holdings?date=YYYY-MM-DD` | Daily positions, cash breakdown, `cash_subaccounts`, margin snapshot |
| `GET /api/accounting/runs/{run_id}/ledger?date_from=&date_to=&account=&page=&page_size=` | Paginated double-entry journal |
| `GET /api/accounting/runs/{run_id}/events` | Corporate-action / trade event timeline |
| `GET /api/accounting/runs/{run_id}/trades` | Fills + rejected orders |
| `GET /api/accounting/runs/{run_id}/export?format=csv\|excel\|pdf&template=board_review\|ic_pack\|fact_sheet` | CSV zip bundle, Excel workbook, or PDF (10-page Board Review default / 4-page IC Pack / 1-page Fact Sheet) |
| `GET /api/accounting/capabilities` | Probe Norgate databases/watchlists/futures sessions available to current entitlement |
| `GET /api/accounting/books`, `/books/{book_id}/trial-balance` | Persisted ledger books and trial balance |

**Accounting result response highlights:** `summary` (`final_nav`, `total_return`,
`annualized_return`, `annualized_vol`, `sharpe`, `sortino`, `calmar`, `omega`, `max_drawdown`,
drawdown duration, ulcer index, historical VaR/CVaR 95, skewness/kurtosis, positive day rate,
best/worst day, trading days, fills, rejected, rejected_by_reason, residuals), `benchmark`
(for `universe_index` runs: index-level symbol/name/kind, nav/returns, metrics and
portfolio-vs-index `comparison`), `fills`, `rejected`, `events`, `exposure`, `cash_by_currency`,
`trial_balance`, `accounting_identity`, `pnl_attribution`, `diagnostics`, `run_id`. Result tabs
in the UI are **Summary**, **Daily Holdings**, **Events / Corporate Actions**, **Ledger**,
**Trades** (with rejected orders and rejections shown in Summary/Trades).

**Project split / OOS enforcement:** if `project_id` is present with `split_stage`, request
`start`/`end` must exactly match the project's split window; while building (and while frozen
before OOS evaluation), any request ending on/after `splits.oos.start` is rejected. After freeze,
two one-time OOS routes exist on the linked saved layered portfolio (must match its sleeve
signature): fixed-layer `/accounting/portfolio/*` (risk optimization ignored/skipped; no
validation optimization needed) or walk-forward `/accounting/optimize` with
`split_stage="oos"` (requires a recorded Validation optimization run on the project). Whichever
runs first records `oos_evaluated=true` and `oos_framework` (`fixed_layers` | `risk_optimization`)
permanently, blocks the other route, and freezes the project forever. `run_accounting_backtest`
/strategy OOS is rejected. There is no OOS reset/unfreeze; live deployment is under construction
(and live actions are blocked for portfolios linked to non-deployed projects).

### 5.2 Settings defaults (single Settings page, `EngineSettings`)

Settings are persisted in `backend/data/settings.json` and read by every accounting/live run
(unless a per-strategy `STRATEGY_SETTINGS` override applies to a single-sleeve run). Key fields /
defaults:

- Portfolio: `base_currency="CAD"`, `aum=10_000_000.0`, `rebalance_frequency="daily"`,
  `min_cash_pct=0.02` (2% free-cash floor), `max_gross_leverage=1.0`.
- Execution/filters: `max_participation_rate=0.03` (3% ADV), `adv_window=30`,
  `auction_spread_bps=2.0`, `slippage_bps=5.0`, `impact_bps=5.0`,
  `commission_per_share=0.005`, `min_commission=1.0`, `futures_commission_per_contract=2.5`,
  `min_price=1.0`, `min_adv_dollars=1_000_000.0`, `carry_residual=True`,
  `max_residual_calendar_days=5`.
- Cash/FX/financing: `cash_parking_spread=0.0`, `financing_spread=0.01`, `fx_spread_bps=5.0`,
  `allow_margin=True`, `allow_revolver=True`, `auto_repay_margin=True`,
  `default_policy_rate=0.0`, `policy_rate_symbols={}`, `fx_symbols={}`, `mer_annual=0.01`,
  `risk_free_rate=0.0`, `short_collateral_ratio=1.02`, `short_borrow_bps=30.0`,
  `cash_sweep_enabled=True`.
- Futures/delisting/data: `futures_contract_offset=0`, `futures_roll_days_before_expiry=5`,
  `delisting_grace_sessions=5`, `delisting_haircut_bps=1000.0`, `norgate_max_workers=12`.
- Legacy cost/tax/agent defaults also live in `EngineSettings`: `commission_bps=1.0`,
  `financing_spread`, `collateral_haircut=1.02`, `margin_mode="institutional"`, Reg-T rates,
  `tax_enabled=False` + tax rates, `agent_base_url`/`agent_model`/`agent_api_key`.

Leverage > 1x requires both margin borrowing and revolver enabled to fund/draw excess exposure
while preserving the free-cash floor; Settings warns otherwise.

### 5.3 MCP tools/resources/prompt (read tools relevant to results/optimization/ML)

Always-on read/compute tools (stdio default; HTTP `/mcp` opt-in token-gated):

- Libraries/projects/settings: `list_strategies`, `get_strategy`, `list_portfolios`,
  `get_portfolio`, `list_projects`, `get_project`, `list_ml_models`, `get_ml_model`,
  `get_settings`, `get_data_coverage`, `list_universes`, `search_symbols`.
- Legacy research engine: `run_backtest` / `get_backtest_result`,
  `run_portfolio_backtest` / `run_saved_portfolio_backtest` / `get_portfolio_backtest_result`,
  `optimize_portfolio` / `get_optimize_result`, `run_strategy`, `get_tear_sheet`.
  (`optimize_portfolio` defaults `optimize_mode="risk_aversion"`; supports legacy modes; returns
  job_id then poll.)
- Authoritative accounting engine: `run_accounting_backtest(code, start, end, symbols=None,
  universe_index=None, lookback_days=0, rebalance_frequency=None, name=None, project_id=None,
  split_stage=None)`, `get_latest_accounting_run`, `get_accounting_holdings(date=None)`,
  `get_accounting_ledger(date_from=None, date_to=None, account=None, page=1, page_size=100)`,
  `get_accounting_events`, `export_accounting_fact_sheet(format="pdf"|"csv"|"excel",
  template="board_review"|"ic_pack"|"fact_sheet")`.
- Write tools (opt-in `HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`): `save_strategy`,
  `update_strategy`, `delete_strategy`, `create_project`, `update_project`, `freeze_project`,
  `deploy_project`, `delete_project`, `update_settings` — accepted mutations append to
  `backend/data/mcp_audit.jsonl`.
- Live tools (opt-in `HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true`): live reads `get_live_account`,
  `get_live_ex_ante_risk(portfolio_id)`, `get_live_ex_post_performance(benchmark_symbol="SPY")`,
  `get_live_blotter(limit=100)`, plus `preview_rebalance` (stages pending action only),
  `list_pending_actions`, and remove-only audited `cancel_all_orders`. No submit-order tool exists.
- Resources: `heimdall://strategies`, `heimdall://projects`, `heimdall://ml-models`,
  `heimdall://settings`, `heimdall://data-coverage`. Prompt: `summarize-strategy(code)`.

See [AGENT_GUIDE.md](AGENT_GUIDE.md) and [MCP.md](MCP.md) for connection recipes and gating.

---

## 6. Best practices for optimized code

### 6.1 No lookahead, ever

- Use only `snapshot.bars` (which is already sliced up to and including `snapshot.as_of`). Do not
  hardcode dates, read external data, or try to reconstruct future bars.
- The timing model is signal day **N** → execute at **N+1** close → first return **N+1 → N+2**.
  Don't compute a signal that assumes same-close execution; the engine enforces the lag, but
  sizing/cost intuition should match it.
- In ML research, fit only on the Train window with `label_date <= train_end` (the framework
  enforces this automatically when `label_date` exists); evaluate variants on Validation; never
  fit/tune on OOS. The project OOS test is one-time and only after freeze.
- Avoid state that peeks across days or survives between contexts: `on_rebalance` should be a
  pure function of `snapshot` (plus constant declarations). Module-level caches that mutate across
  dates are risky under warmup, multi-sleeve, and parameter walk-forward reruns — recompute from
  bounded history instead.

### 6.2 Vectorize and bound your lookback window *before* pandas transforms

The dominant cost in a strategy is per-symbol scoring inside `on_rebalance` multiplied by
(rebalance days × universe size). Engine-side slicing/accounting is already vectorized.

- **Slice first, transform second.** Never call `pct_change()`/`.ewm()`/`.rolling()` over a
  full history when you only need the last `N`: pandas pays per-call overhead regardless of
  window size. Example: `closes.tail(61).pct_change().dropna()` rather than
  `bars["close"].pct_change().dropna().tail(60)`.
- **Prefer raw NumPy in hot per-symbol loops** when scoring every name over a large universe at
  a fast cadence. Calling `.to_numpy(dtype=float)` once and using `np.diff`, `np.mean`, `np.std`
  is typically far faster than chains like
  `tail().pct_change().dropna().std()`/`.ewm()` (measured ~15–45x on full-universe runs; see
  `docs/WRITING_STRATEGIES.md` and `docs/ENGINE_ISSUES.md`).
- **Mind `ddof`.** `pandas.Series.std()` defaults to `ddof=1`; `numpy.std()` defaults to
  `ddof=0`. Pass `ddof=1` explicitly when matching pandas-based logic.
- For EMA/Wilder smoothing, a small bounded Python loop over the last ~60–100 values (after
  slicing) is simpler and often faster than chained `.ewm()` calls.
- Don't rebuild the same full-history arrays when a scalar read suffices
  (`closes.iloc[-1] / closes.iloc[-N] - 1`).
- Keep pandas/NumPy objects small: slice each symbol's frame to the maximum history your signal
  needs (e.g. `df[["close", "volume"]].iloc[-360:]`) before calling `ml.build_panel`, and avoid
  copying full universes into Python lists of dicts when not needed.

### 6.3 Declare warmup and rebalance cadence correctly

- **`WARMUP_DAYS` is calendar days.** Convert trading-day lookbacks with a buffer (~1.45× plus
  holidays): 60 trading days ≈ 90–110 calendar; 200 trading days ≈ 300–320; 252+21 skip for
  12-1 momentum ≈ 400. The effective lookback is `max(request lookback_days, WARMUP_DAYS,
  STRATEGY_SETTINGS warmup/lookback)`. If the vendor data doesn't cover the requested warmup,
  the run's effective start shifts to `data_coverage_start + WARMUP_DAYS` (shown in
  `diagnostics.warmup` / UI banner), and if that lands on/after `end` the run errors.
- **`REBALANCE_FREQUENCY` should match the signal horizon.** Monthly rebalancing calls
  `on_rebalance` only on the first trading day of each month — about **21× fewer calls** than
  daily over the same window — so slow signals (12-1 momentum, 200-day trend, monthly ML) should
  declare `"monthly"`; medium signals `"weekly"`; only fast-decaying signals (5-day reversal,
  daily-reset overlays, oscillators) need `"daily"`. Off days carry prior weights with zero
  turnover/new cost.
- `{}` on some days is valid (100% cash / cash parking). If every day is empty unintentionally,
  your signal likely lacks history; check `empty_weight_days` in diagnostics and raise
  `WARMUP_DAYS`/pick a later start.

### 6.4 Whole-share accounting implications

- Target weights are intentional fractions of NAV, but the accounting engine trades **whole
  shares** (equities) and **integer contracts** (futures). Small positions/high-priced shares
  round; don't build strategies that rely on fractional-share precision.
- **Settings filters and liquidity caps apply to orders:** opening/increasing orders are subject
  to point-in-time membership, `min_price`, `min_adv_dollars`, and the per-day ADV participation
  cap (`max_participation_rate`, default 3%); excess clips into residual orders carried forward
  until `max_residual_calendar_days` or dropped if carry is off. Exits/reductions remain allowed
  for any tradable name. A "flat"/low-exposure result on a small-cap universe at high AUM is
  often capacity/rejections, not missing signal — inspect `Rejections & Execution Exceptions`
  and the `Liquidity / capacity limited` banner/diagnostics, and size AUM/universe/participation
  realistically.
- **Exposure scaling:** unlevered targets reserve the `min_cash_pct` floor (default 2%) from own
  capital; levered weights up to `max_gross_leverage` require both margin and revolver enabled
  in Settings to fund/draw excess while keeping the floor. `allow_margin`/`allow_revolver`
  warnings in Settings matter.
- **Shorts:** negative weights open whole-share short positions with restricted collateral
  (`short_collateral_ratio`, default 1.02 × short market value) tracked in per-short ledger
  subaccounts, daily borrow fee accrual (`short_borrow_bps`), and short dividend payments.
  Dollar-neutral L/S books may declare `RECOMMENDED_MARGIN_MODE = "reg_t"` as an informational
  hint on legacy API runs, but the accounting engine's settings/Risk controls still govern.
- **Costs are handled by the engine**, not by your weights: auction spread, slippage, impact,
  commissions, MER, financing, FX spread, short borrow/parking rates come from Settings (or a
  strategy's `STRATEGY_SETTINGS`/legacy `cost_model`). Don't manually deduct costs from target
  weights.

### 6.5 Point-in-time membership, delistings and data hygiene

- Prefer **point-in-time index universe** (`universe_index`) over hardcoded ticker lists:
  `snapshot.bars` only contains that day's actual constituents, so a strategy written with
  `snapshot.bars.keys()` is survivorship-bias-free by construction. Don't add names that
  aren't in `snapshot.bars` on that date.
- In the accounting engine, a departed index name simply disappears from `snapshot.bars`; the
  execution layer handles selling residual holdings (and emits `index_removal_exit` events for
  equity sells of non-members). The legacy API's `enforce_membership_eligibility=True` is an
  optional stricter mode (cannot newly buy departed names; held departed names stay visible but
  can only shrink toward 0). Don't assume it's on in Strategy Console/accounting.
- Check `len(bars)` and guard against missing/NaN/zero prices or volumes before dividing. A
  delisted symbol's frame stops growing; handle stale/empty data gracefully (skip the name rather
  than crashing the whole day).
- Symbol conventions: Canadian equities end `.ca` (e.g. `RY.ca`), delisted names include their
  delisting date (e.g. `ACO.Y-202512.ca`), US names have no suffix, continuous futures start with
  `&`, dated futures look like `ES-2026H`, FX pairs are six-letter crosses (`CADUSD`/`USDCAD`),
  economic/rate series start with `%`.
- Notebook vs strategy adjustment: `data.bars(..., adjusted=False)` returns **raw** OHLC plus
  `adj_*` columns; `adjusted=True` swaps OHLC to adjusted signals and adds `close_raw`. In
  Strategy Console, `snapshot.bars[sym]` OHLC are already CAPITAL-adjusted for signals. Keep this
  straight when porting code between notebook and strategy.
- No fundamentals, sector classifications, intraday quotes, order-book/liquidity depth, or daily
  index constituent weights are exposed inside `snapshot.bars`; only the EOD price/volume/
  dividend/split/futures columns listed above. Don't write strategy code expecting unavailable
  data.

### 6.6 ML-specific best practices

- Fit on Train only (`train_start`, `train_end`; label-date guard active), evaluate/tune on
  Validation; never refit or tune on OOS. Saving an artifact freezes feature spec + scaler +
  coefficients for read-only use in Strategy Console/OOS/live (`ml.load_model`; `.fit` raises).
- Keep `feature_windows`, `label_horizon`, `include_volume`, and the bar-adjustment convention
  consistent between training in the notebook and `ml.build_panel(bars, ...)` in the strategy.
  Saved models require the exact feature columns stored in `feature_columns_`.
- Bound history before `build_panel` (e.g. `MAX_HISTORY = 360` rows per symbol, minimum 130
  rows and enough warmup). Building panels for hundreds of names over long histories on every
  rebalance is expensive; monthly refits/cadence and bounded slices keep runs responsive.
- `CrossSectionalModel` uses `predict_proba` as continuous scores for `LogisticClassifier` in
  `predict_scores`/`evaluate`; `fit` converts labels to binary `y > 0`. For a direction
  classifier in notebooks, create an explicit binary label column (e.g. `direction`) and pass
  `label_column="direction"` (as the built-in ML Logistic example does).
- Only Ridge and Logistic models inside `CrossSectionalModel` can be saved; artifacts are plain
  JSON (no pickle), so don't expect arbitrary model classes/extensions.
- `ml.save_model` is notebook-only and raises on duplicate names unless `overwrite=True`; deleting
  artifacts is via `DELETE /api/ml-models/{id_or_name}` or API/MCP, not inside the strategy
  sandbox.

### 6.7 Memory, scale and runtime tips

- Large universe + daily rebalance is the worst case: reduce cadence to weekly/monthly if the
  signal allows, bound lookbacks, and prefer raw NumPy. Raise Settings **Norgate parallel fetch
  workers** for large index loads (more concurrent localhost NDU HTTP requests).
- Strategy execution deadline is wall-clock checked **between rebalance days** (default 60s in
  the legacy engine; background jobs also carry a 15-minute polling ceiling) and global jobs are
  capped (`HEIMDALL_MAX_CONCURRENT_JOBS`, default 2). It cannot hard-kill a single hung
  `on_rebalance` call; keep per-day work bounded and avoid infinite loops/giant allocations.
- Notebook output is bounded (table first 200 rows, stdout 30k chars); print only summaries.
  Fetches run per cell against live Norgate (nothing persisted to disk), so keep symbol lists and
  date ranges reasonable while iterating.
- Use the UI progress bar / job polling APIs for long ledger runs; each successful accounting
  run replaces the previous latest run artifacts, so export reports you want to keep.

---

## 7. Worked examples index

| ID | Where | Task | Section |
|---|---|---|---|
| R1 | Research notebook | Explore a symbol, column list, PIT index members/changes and chart | [§2.4](#24-research-lab-examples) |
| R2 | Research notebook | Load a bounded PIT universe and summarize returns | [§2.4](#24-research-lab-examples) |
| R3 | Research notebook | Train/evaluate a cross-sectional Ridge model on Train→Validation and save it | [§2.4](#24-research-lab-examples) |
| R4 | Research notebook | List and load a saved model read-only and score a panel | [§2.4](#24-research-lab-examples) |
| S1 | Strategy Console | Equal-weight PIT index portfolio (monthly beta core) | [§3.3](#33-strategy-examples) |
| S2 | Strategy Console | Cross-sectional 3-month momentum, top-N | [§3.3](#33-strategy-examples) |
| S3 | Strategy Console | Short-term mean reversion (5-day reversal, weekly) | [§3.3](#33-strategy-examples) |
| S4 | Strategy Console | Dollar-neutral long/short low volatility | [§3.3](#33-strategy-examples) |
| S5 | Strategy Console | Load a saved ML model read-only in `on_rebalance` | [§3.3](#33-strategy-examples) |
| S6 | Strategy Console | Continuous futures `&ES` trend with roll configuration | [§3.3](#33-strategy-examples) |
| S7 | Strategy Console | `PARAMS`/`PARAM_GRID` walk-forward-ready strategy | [§3.3](#33-strategy-examples) |
| S8 | Strategy Console | Liquidity-filtered equal weight + `STRATEGY_SETTINGS` overrides | [§3.3](#33-strategy-examples) |
| O1 | API (legacy optimizer) | Custom `weighting_code` script mixing risk-budget and min-variance solves | [§4.3](#43-legacy-fast-engine-risk-optimizer--research-endpoints) |
| O2 | API | Accounting Validation optimization request + how to read diagnostics | [§4.5](#45-example-api-requests-for-optimization) |
| O3 | API (legacy optimizer) | Risk-budget mode with resampling/stress tests/benchmarks | [§4.5](#45-example-api-requests-for-optimization) |

---

## 8. Common gotchas & unsupported assumptions

| Symptom / assumption | Cause / reality | Fix |
|---|---|---|
| `NameError: name 'data' is not defined` in Strategy Console | `data` exists only in Research Lab notebooks | Use `snapshot.bars` in strategies; do research/data inspection in Research Lab |
| `ImportError: imports are not allowed…` / `KeyError: '__import__'` | Arbitrary imports are blocked; strategy restricted `__import__` only permits numpy/pandas module roots; notebook safe builtins have no `__import__` | Use injected `pd`, `np`, `data`, `ml`, `plot`; no `import requests/math/os/...` |
| `KeyError: '__import__'` or method error on a NumPy/Pandas call | Calling into a library path that needs an unexposed import; or using a Python builtin not in the safe list (e.g. `bytes`/`format` in strategy code) | Stick to injected objects and documented builtins; check exact builtin lists in §2.1/§3.2 |
| `PermissionError: … beyond the current project data limit … OOS data is locked until the project is frozen` | Building/frozen-before-OOS project caps notebook and explorer data at Validation end | Use dates ≤ Validation end while building; complete freeze + one-time OOS evaluation for normal OOS inspection |
| `Requested dates … do not match project validation window …` | Sending `project_id` with a `split_stage` but dates different from that split window | Use the project's exact split dates from `GET /api/projects/{id}` or custom dates with no stage (still must end before OOS start while building) |
| Backtest starts later than requested / `Warmup start adjusted` banner | `WARMUP_DAYS` more calendar days than data coverage allows before requested start; engine moves effective start to `data_coverage_start + warmup` | Lower `WARMUP_DAYS`, choose a later start/end range, or verify Norgate coverage |
| Strategy run errors: not enough price history for warmup | Effective start >= end after warmup resolution | Widen date range, start later/end earlier, or reduce `WARMUP_DAYS`/lookback |
| Strategy returns flat/low exposure despite signals | Whole-share rounding, ADV participation cap, residual expiry, min price/ADV filters, short collateral/borrow, universe changed; or weights are too concentrated for price/liquidity | Inspect Rejections & Execution Exceptions, `execution_capacity`, `Warmup` diagnostics; raise AUM/cap/universe liquidity or relax filters; remember every test is ledger whole-share |
| `on_rebalance` returns a `pd.Series`/list and job fails | Contract requires a plain `dict` of symbol → float | Return `return weights.to_dict()` or build a dict |
| All-empty weights every day | Strategy lacks history, has a bug, or guard returns `{}` | Check `empty_weight_days`; `{}` is valid 100% cash (cash parking), so if unintended add warmup/check symbol loop |
| `RuntimeError: Loaded ML model artifacts are read-only; create a new CrossSectionalModel to retrain.` | Calling `.fit()` on a model returned by `ml.load_model` | Train a new `ml.CrossSectionalModel` in Research Lab; use loaded artifact only for `predict_scores`/`weights`/`evaluate` |
| `RuntimeError: Strategy code has no PARAM_GRID declared` from param walk-forward | User called `/api/backtest/param-walk-forward` on code without `PARAM_GRID`/`PARAMS` read at call time | Declare `PARAMS` and `PARAM_GRID`; read `PARAMS[...]` inside `on_rebalance` (not into a module constant) |
| `PARAMS` overrides don't change results during param walk-forward | Strategy copied values into module constants at import time, or ignored `PARAMS` | Read `PARAMS["NAME"]` at call time inside `on_rebalance` |
| Continuous futures `&ES` errors (`needs a Norgate futures contract list…` / `continuous_futures_not_tradable`) | Missing Norgate futures entitlement/contracts, alias typo, using alias in a path that doesn't resolve roll schedules, or returning alias weight without universe containing it | Use Strategy Console/accounting with fixed symbols `["&ES"]`; ensure futures data entitlement; configure `futures_contract_offset`/roll days; continuous aliases are signal-only and resolved for execution |
| Notebook `df["close"]` differs from strategy `snapshot.bars[sym]["close"]` | Notebook `data.bars(adjusted=False)` returns raw OHLC (+ separate `adj_*`); strategy sees CAPITAL-adjusted OHLC as `open/high/low/close` | Pass `adjusted=True` in notebooks (or use `adj_close`) to match strategy signal prices |
| Notebook cell error isn't raised to caller | Errors are returned as `{ok: false, error: "Type: message"}` in the executed cell result | Inspect `error` field / UI output; fix cell |
| Notebook variables "disappear" | New notebook/open starts a new session, process restart clears in-memory kernels, or >64 sessions LRU evicts oldest | Keep same `session_id`/notebook; rerun initial cells; kernel reset endpoint clears intentionally |
| `data.bars` raises `KeyError: No Norgate data for ...` | Unknown/wrong symbol suffix, range outside licensed coverage, or delisted date outside history | Verify symbol with `data.search`/`data.instrument`; adjust dates/universe entitlement |
| `AttributeError`/`KeyError` on optional bar column | Optional column absent for that asset/vendor (e.g. `volume` missing, futures fields) | Guard column presence (`if "volume" in df.columns`) and skip names without needed data |
| ML `label_column`/feature errors | Custom label column missing from panel, or loading a model with a feature spec that doesn't match the new panel; `build_panel` returned empty | Rebuild panel with same windows/volume conventions; keep custom label column (e.g. `direction`) in panel; check `ml.feature_columns(panel)` before fit |
| Model save fails (`Only RidgeRegressor and LogisticClassifier can be saved…` / `Model must be fitted before saving`) | Unsupported estimator class or unfitted model | Use Ridge/Logistic inside `CrossSectionalModel`, call `fit` first; same name requires `overwrite=True` |
| UI Risk & Optimization only offers target TE, not walk-forward/risk-budget modes | Current `/risk` UI calls accounting `/accounting/optimize` with `target_te` + ex-ante target TE; legacy `/api/risk/optimize` exposes additional modes | For advanced legacy modes (`risk_aversion`, `risk_budget`, `volatility_target`, `min_variance`, `custom`, `treynor_black`) or `/risk/walk-forward`/`/backtest/param-walk-forward`, call the REST API/MCP (legacy fast engine); accounting results/exports differ from legacy tear sheets |
| Accounting result differs from legacy `/api/backtest`/`/api/risk` | Accounting is whole-share ledger execution with Settings cash/leverage/costs/short/futures; legacy is vectorised continuous-weight approximation (unless `whole_shares=True`) | Use Strategy Console/Portfolio/Risk UI or `/api/accounting/*` for the authoritative ledger result; use legacy APIs only for extra research diagnostics/modes |
| Taxes not shown in accounting result | `tax_model` is only wired into legacy engine and requires `whole_shares=True`; accounting results disclaim tax effects | Use legacy `/api/backtest` (or `/portfolio`/`/risk`) with `whole_shares=True` + `tax_model.enabled=True` if you need the tax estimate; don't expect taxes in accounting exports |
| OOS optimization request rejected with "Run a Validation optimization … first" | Current backend requires a recorded Validation optimization on the project before an optimize OOS request on a frozen project | Run optimize on the project's Validation window while building (with `project_id` + `split_stage="validation"`); or use the fixed-layers one-time OOS in Portfolio & Layers |
| Changing project dates returns 409 / no unfreeze | Project dates are immutable at creation; freeze/deploy are irreversible; no OOS reset | Choose dates carefully at creation; create a new project if you need different splits |
| Exports/downloads return base64/MCP error "No accounting run found yet" | MCP accounting reads/exports operate on the single latest stored accounting run; only one run is retained | Run `run_accounting_backtest` (or a UI accounting run) first; each new run replaces prior latest artifacts |
| Notebook or strategy code hangs/times out | In-process exec has no hard preemption; strategy deadline checks between days; single hung call can block | Bound loops; avoid huge universes/daily pandas; restart the backend if a call is stuck |

---

## 9. Source pointers

- Research notebook runtime / DataAPI / `plot` / safe builtins / limits:
  `backend/app/research/notebook.py`
- Research data service (search/index details/snapshots) and Norgate live source (bar columns,
  instrument metadata, PIT membership, futures contracts):
  `backend/app/research/service.py`, `backend/app/data/norgate_live_source.py`,
  `backend/app/data/norgate_live_feed.py`, `backend/app/accounting/instruments.py`
- ML framework: `backend/app/research/ml_framework.py`, `backend/app/core/ml_model_store.py`,
  `backend/app/api/ml_models.py`, `docs/ML_FRAMEWORK.md`
- Strategy runner / snapshot / declarations / overrides:
  `backend/app/engine/runner.py`, `backend/app/engine/strategy.py`,
  `backend/app/core/strategy_overrides.py`, `backend/app/core/warmup.py`,
  `backend/app/core/strategy_examples.py`, `docs/WRITING_STRATEGIES.md`
- Accounting engine & optimizer path:
  `backend/app/accounting/service.py`, `backend/app/api/accounting.py`,
  `backend/app/accounting/simulator.py`, `backend/app/accounting/execution.py`,
  `backend/app/core/settings_store.py`, `docs/ACCOUNTING.md`
- Legacy fast engine / risk optimizer / walk-forward / param walk-forward:
  `backend/app/engine/backtest.py`, `backend/app/engine/sleeves.py`,
  `backend/app/engine/weighting.py`, `backend/app/api/risk.py`, `backend/app/api/backtest.py`,
  `backend/app/api/portfolio.py`, `backend/app/analytics/*`
- MCP: `backend/app/mcp/*`, `docs/MCP.md`, `docs/AGENT_GUIDE.md`
- Human guide / page: `docs/USER_GUIDE.md`, `/guides`, `/guides/examples`
