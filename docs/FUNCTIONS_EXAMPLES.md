# Heimdall Functions & Examples

A concise reference for the active Heimdall research sandboxes, Strategy Console runtime,
accounting optimizer and platform APIs — plus copyable worked examples and practical gotchas.

**Sources of truth (active product):**

- `backend/app/research/notebook.py` — Research Lab runtime (`data`, `plot`, safe builtins, kernel, limits)
- `backend/app/research/ml_framework.py` — `ml` helper API, models and plain-JSON artifacts
- `backend/app/engine/runner.py` + `backend/app/engine/strategy.py` — Strategy Console runtime, snapshot and builtins
- `backend/app/accounting/service.py` + `backend/app/analytics/optimizer.py` — ledger-backed accounting and walk-forward target-TE optimization
- `backend/app/api/accounting.py` — accounting run, result, export and optimizer endpoints
- `backend/app/core/strategy_overrides.py` + `backend/app/core/settings_store.py` — `STRATEGY_SETTINGS` and Settings defaults
- `backend/app/mcp/*` — MCP read/write/live tools, resources and prompt

Companion guides: [USER_GUIDE.md](USER_GUIDE.md), [AGENT_GUIDE.md](AGENT_GUIDE.md),
[WRITING_STRATEGIES.md](WRITING_STRATEGIES.md), [ML_FRAMEWORK.md](ML_FRAMEWORK.md),
[ACCOUNTING.md](ACCOUNTING.md), [API.md](API.md), [MCP.md](MCP.md).

> **Scope / safety.** These are trusted-operator research sandboxes, not a hardened multi-tenant
> security boundary. They are not investment advice, and backtests are hypothetical simulations.
> Live trading is IBKR paper-only and no strategy, notebook or MCP tool can place orders.

---

## Contents

1. [Environments at a glance](#1-environments-at-a-glance)
2. [Research Lab notebooks](#2-research-lab-notebooks)
3. [Strategy Console runtime](#3-strategy-console-runtime)
4. [Accounting & optimization](#4-accounting--optimization)
5. [Platform, settings, exports & MCP](#5-platform-settings-exports--mcp)
6. [Best practices](#6-best-practices)
7. [Worked examples](#7-worked-examples)
8. [Gotchas & failure modes](#8-gotchas--failure-modes)
9. [Source pointers](#9-source-pointers)

---

## 1. Environments at a glance

| Environment | Injected / available | Data & columns | Execution model | Key rules |
|---|---|---|---|---|
| **Research Lab notebook** (`/research`, `POST /api/research/execute`) | `pd`, `np`, `ml` (including `save_model`), `data`, `plot`; notebook safe builtins; no `__import__` | Live Norgate bars via `data.bars(...)`; `adjusted=True` swaps OHLC to split-continuous signal prices and adds `close_raw` | Data fetched per cell in memory; nothing cached to disk | Persistent variables per `session_id`; tables cap at 200 rows; stdout caps at 30,000 chars; project data capped at Validation end while building or frozen before OOS evaluation |
| **Strategy Console / Portfolio & Layers / Risk & Optimization** | `pd`, `np`, `ml` (no `ml.save_model`); strategy safe builtins + restricted `__import__` for `numpy`/`pandas` roots; `on_rebalance(snapshot)` | `snapshot.as_of`; `snapshot.bars[sym]` = CAPITAL-adjusted `open/high/low/close`, `volume`, `dividend`, `split_factor`, `split_ratio`, optional `adj_*`, `turnover`, `unadjusted_close`, futures `open_interest`/`delivery_month` | Ledger-backed accounting engine; whole shares / integer futures; signal day N executes at N+1 close | Project dates immutable; OOS hidden until freeze + one-time OOS test; frozen/deployed projects lock linked strategy, portfolio and optimization pages; notebooks read-only |
| **Accounting optimizer** (`POST /api/accounting/optimize`) | Sleeves (`on_rebalance` code + universe), bounds, target TE, allocation cadence | Sleeve return histories come from standalone ledger-engine simulations | Walk-forward target-TE sleeve allocation; target weights execute at T+1 close; final blend re-simulated through the ledger engine | `target_tracking_error` is annualized ex-ante TE (`> 0`, `<= 2`); bounds keys match sleeve names; `max_gross_leverage`/`min_cash_pct` come from Settings (single-sleeve code overrides allowed) |
| **MCP / REST** | Same backend handlers as the UI; MCP stdio by default, optional token-gated HTTP `/mcp` | JSON responses; base64 exports | Accounting tools use the ledger-backed accounting engine | Write tools and live tools are opt-in; accepted writes append to the MCP audit log; no tool can place orders |

Neither sandbox allows arbitrary imports, file I/O, network calls or `open()`. Use injected
`pd`, `np`, `ml`, `data` and `plot`. In Strategy Console the only restricted `__import__` shim
allows internal `numpy`/`pandas` lazy imports.

---

## 2. Research Lab notebooks

### 2.1 Runtime, kernel and limits

`POST /api/research/execute` accepts `{code, session_id?, project_id?}` and executes one cell.

- **Injected objects:** `pd`, `np`, `ml` (full notebook ML API), `data` (DataAPI) and `plot`.
- **Notebook safe builtins:**
  - Types: `bool`, `dict`, `float`, `int`, `list`, `set`, `str`, `tuple`, `frozenset`, `bytes`
  - Functional/math: `abs`, `all`, `any`, `enumerate`, `filter`, `iter`, `len`, `map`, `max`,
    `min`, `next`, `range`, `reversed`, `round`, `sorted`, `sum`, `zip`, `format`, `pow`,
    `divmod`, `slice`, `repr`, `chr`, `ord`, `bin`, `hex`, `oct`, `callable`, `hash`
  - Introspection: `getattr`, `hasattr`, `isinstance`, `issubclass`, `type`
  - IO/errors: `print`, `Exception`, `ValueError`, `TypeError`, `KeyError`, `IndexError`,
    `AttributeError`, `ZeroDivisionError`, `RuntimeError`, `StopIteration`, `ArithmeticError`,
    `NameError`, `ImportError`, `NotImplementedError`
  - Not available: `__import__`, `open`, `eval`, `exec`, `compile`, `input`.
- **Sessions:** passing the same `session_id` keeps variables in an in-memory LRU kernel bounded
  to 64 sessions; omitting `session_id` runs ephemeral. Reset with
  `POST /api/research/notebooks/{notebook_id}/kernel/reset`.
- **Result rendering:** the cell's last expression (or a `result` variable) renders. DataFrame
  and Series become tables (first 200 rows plus `truncated`), plot specs become charts,
  dict/list/ndarray become JSON, primitives become value/text, and other objects use `repr`.
  `stdout` is capped at 30,000 chars. Failures return `{ok: false, error: "Type: message"}` and
  do not crash the kernel.
- **Notebook CRUD:** `GET/POST /api/research/notebooks`, `GET/DELETE
  /api/research/notebooks/{notebook_id}`. A notebook linked to a frozen project is read-only and
  cannot execute or save ML models.
- **Project data cap:** with `project_id` supplied, `data` receives a max date of
  `splits.validation.end` while the project is `building` or `frozen` before `oos_evaluated` is
  recorded. Explicit `end`/`start`/`as_of`/`index_details` dates past the cap raise
  `PermissionError`; `data.bars` with omitted `end` auto-clamps; omitted `index_details.as_of`
  defaults to the cap and `current_members` mirrors `members`. After the one-time OOS evaluation
  is recorded, normal inspection access is allowed.

### 2.2 `data` — DataAPI reference

All methods are attributes on the injected `data` object.

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `data.search` | `search(query: str, limit: int = 20) -> dict` | `{"securities": [{symbol, name, database, asset_class, delisted}], "indices": [{name, kind}]}` | Live Norgate catalog search; `limit` clamped to 1–100; empty query returns indices only with `securities=[]` |
| `data.instrument` | `instrument(symbol: str) -> dict` | Instrument field dict: `symbol`, `asset_class`, `currency`, `exchange`, `name`, `domicile`, `point_value`, `tick_size`, `initial_margin`, `maintenance_margin`, `lot_size`, `is_continuous`, `futures_market`, `futures_session`, `last_trade_date` | Raises `ValueError` for unknown/unsupported symbols; Decimal fields may serialize as strings when printed/rendered — convert with `float(...)` before math |
| `data.indices` | `indices() -> list[str]` | Sorted Norgate watchlist/index names | Trailing `" Current & Past"` watchlist suffix is stripped |
| `data.index_members` | `index_members(index_name: str, as_of=None) -> pd.DataFrame` | DataFrame with columns `symbol`, `name` | Convenience point-in-time constituent frame; when a project data cap is active, omitted `as_of` defaults to Validation end rather than today. |
| `data.index_details` | `index_details(index_name: str, as_of=None, start=None, end=None) -> dict` | `{name, as_of, members: [{symbol, name}], member_count, current_members, current_member_count, changes, roster_count}` | Point-in-time membership when `as_of` is given (latest membership date ≤ `as_of`); `changes` is `None` unless `start < end`, otherwise `{start, end, added: [{symbol, name, date}], removed: [...], added_count, removed_count}` with lists capped at 200 and full counts. Unknown index raises `KeyError`. Under a project cap, omitted dates default to/clamp at Validation end, current roster mirrors members, and explicit dates past the cap raise `PermissionError` |
| `data.bars` | `bars(symbol: str, start=None, end=None, adjusted: bool = False) -> pd.DataFrame` | Date-indexed (normalized sorted `DatetimeIndex`) daily bars | Defaults: `end` = today (auto-clamped to project cap); `start` = `end - 760 calendar days`. `KeyError` if no data in range; `PermissionError` if explicit `start`/`end` is beyond the project cap |
| `plot` | `plot(value, title: str = "", kind: str = "line") -> dict` | Chart spec `{__chart__, title, kind, series: [{name, points: [{date, value}]}]}` | Accepts `pd.Series`, `pd.DataFrame` (numeric columns become series; non-numeric skipped), or dict (`{index: value}`). Existing chart spec dicts pass through. Raises `TypeError` otherwise. Make `plot(...)` the cell's final expression to render |

**`data.bars` columns:**

- Base: `open`, `high`, `low`, `close`, `volume`.
- Optional when returned by the vendor/asset class: `turnover`, `unadjusted_close`,
  `open_interest`, `delivery_month`, `adj_open`, `adj_high`, `adj_low`, `adj_close`.
- `dividend` and `split_factor` are added and filled (0.0 / 1.0) when available; `split_factor`
  is inferred from CAPITAL-adjusted vs raw close.
- `adjusted=False` (default): OHLC are raw/unadjusted with `adj_*` alongside.
- `adjusted=True`: adds `close_raw` (raw close) and replaces `open/high/low/close` with `adj_*`
  when present (CAPITAL-adjusted, split-continuous signal prices). Use this for returns, signals
  and ML panels so notebook prices match strategy signal prices.
- Column presence varies by symbol; guard optional columns with `if "volume" in df.columns`.

### 2.3 `ml` — AI/ML API reference

`ml` is shared between notebooks and strategy code, except `save_model` exists only in notebooks
while the project is building. Loaded artifacts are always read-only.

| Function / object | Signature (defaults) | Returns / behavior |
|---|---|---|
| `ml.build_panel` | `build_panel(bars_by_symbol, *, feature_windows=(5, 21, 63), label_horizon=21, include_volume=True) -> pd.DataFrame` | MultiIndex `(date, symbol)` panel. Requires `close` per input frame; uses `volume` when present and `include_volume=True`. Invalid `label_horizon < 1` or no positive windows raises `ValueError`. Returns an empty frame with only `forward_return` when no symbol has usable data; symbols with fewer than 2 valid closes are skipped |
| `ml.feature_columns` | `feature_columns(panel, label_column="forward_return") -> list[str]` | Numeric feature columns excluding the label column; `label_date` is non-numeric and excluded |
| `ml.weights_from_scores` | `weights_from_scores(scores, *, top_n=10, long_short=False, dollar_neutral=False, gross=1.0) -> dict[str, float]` | Long-only: top `top_n` by score, each `gross / n`. Long/short is triggered by `long_short=True` or `dollar_neutral=True`: `n = max(1, min(top_n, len(scores)//2))`, longs top `n`, shorts bottom `n`, each leg `gross/2`, weight `±(gross/2)/n`. Returns `{}` for empty/`top_n < 1`/`gross <= 0` or fewer than 2 names for long/short |
| `ml.RidgeRegressor` | `RidgeRegressor(alpha=10.0, fit_intercept=True)` | `.fit(X, y) -> self`, `.predict(X)`; closed-form standardized ridge with `StandardScaler`; attributes `coef_`, `intercept_`, `scaler_`; validates `alpha >= 0` and at least 2 finite rows |
| `ml.LogisticClassifier` | `LogisticClassifier(l2=1.0, learning_rate=0.25, epochs=300, threshold=0.5)` | `.fit(X, y) -> self`, `.predict_proba(X)`, `.predict(X)` (0/1 by `threshold`). Converts labels to binary `y > 0`; deterministic full-batch gradient descent; validates `l2 >= 0`, `learning_rate > 0`, `epochs >= 1`; single-class training returns a constant class probability |
| `ml.StandardScaler` | `StandardScaler(mean_=None, scale_=None)` | `.fit(X)`, `.transform(X)`, `.fit_transform(X)`; `transform` replaces NaN/inf with 0.0; scale 1.0 for non-finite/near-zero std; must be fitted first |
| `ml.CrossSectionalModel` | `CrossSectionalModel(model=None, *, label_column="forward_return", read_only=False)` | Wrapper for fitting, scoring, target-weight construction and evaluation of a cross-sectional panel; defaults to `RidgeRegressor(alpha=10.0)` |
| `.fit` | `fit(panel, *, train_start=None, train_end=None, feature_columns=None) -> CrossSectionalModel` | Fits only rows inside inclusive `[train_start, train_end]` with finite labels and complete features. If `train_end` is given and `panel` has `label_date`, also requires `label_date <= train_end` (prevents label leakage). Stores ordered `feature_columns_`. `RuntimeError` when `read_only`; `ValueError` for invalid panel/label/features/rows |
| `.predict_scores` | `predict_scores(panel, *, as_of=None) -> pd.Series` | Scores latest panel date `<= as_of` (or latest date); Series indexed by symbol, name `"score"`. Uses `predict_proba` as continuous scores when available (logistic), else `predict`. Empty float Series when no usable dates/features; duplicate symbols averaged |
| `.weights` | `weights(panel, *, as_of=None, top_n=10, long_short=False, dollar_neutral=False, gross=1.0) -> dict[str, float]` | `weights_from_scores(predict_scores(panel, as_of=as_of), ...)`; returns `{}` when no scores |
| `.evaluate` | `evaluate(panel, *, start=None, end=None) -> dict` | `{n_dates, n_obs, ic, rank_ic, hit_rate}`: average daily Pearson IC, Spearman rank IC, sign-agreement hit rate. Days with fewer than 3 usable rows or constant predictions/labels are skipped; fields are `None` if nothing is scorable. `end` also filters `label_date <= end` when `label_date` exists; bounds inclusive |
| `.export_state` / `.from_state` | `export_state() -> dict`; `from_state(state, *, read_only=True) -> CrossSectionalModel` | JSON state contains `label_column`, `feature_columns`, `model_type`, hyperparameters, `scaler {mean, scale}`, `coef`, `intercept`. Only RidgeRegressor/LogisticClassifier are exportable; `from_state` defaults read-only; dimensions and finite values are validated |
| `ml.save_model` | `save_model(name, model, *, description="", metrics=None, overwrite=False) -> dict` | **Notebook-only while building.** Requires padded fitted `CrossSectionalModel` wrapping RidgeRegressor/LogisticClassifier. Writes plain JSON to `backend/data/ml_models.json` (no pickle/code). Duplicate name raises `ValueError` unless `overwrite=True`. Summary keys: `id, name, description, model_type, label_column, feature_columns, n_features, metrics, created_at, updated_at` |
| `ml.load_model` / `ml.list_models` | `load_model(identifier: str) -> CrossSectionalModel`; `list_models() -> list[dict]` | Load by id or name read-only (`read_only=True`, `.fit(...)` raises `RuntimeError`); missing raises `KeyError`. Available in notebooks, Strategy Console, OOS and live code. `list_models` returns summaries without raw coefficients |
| `ml.default_splits` | `default_splits(start=None, end=None, ratios=(0.6, 0.2, 0.2)) -> DateSplits` | Alias of shared split helper; defaults `2025-06-02` → `2026-12-15`; ratios by inclusive calendar days; requires at least 3 calendar days. Returns `.train/.validation/.oos` DateRanges (`.start`, `.end`) and `.as_dict()` |

**`ml.build_panel` exact columns:**

- `ret_1` — `close.pct_change(fill_method=None)` (non-positive closes become NaN)
- For each sorted unique positive window `w` in `feature_windows`:
  - `mom_{w}` — `close / close.shift(w) - 1`
  - `vol_{w}` — `rolling(w, min_periods=max(2, min(w, 10))).std(ddof=0) * sqrt(252)`
- `ma_gap_21` — `close / close.rolling(21, min_periods=10).mean() - 1`
- `ma_gap_63` — `close / close.rolling(63, min_periods=20).mean() - 1`
- `volume_trend` — when `include_volume=True` and `volume` exists:
  `log(mean_vol_5d / mean_vol_63d)` where `mean_vol_5d` uses `rolling(5, min_periods=2)`
  and `mean_vol_63d` uses `rolling(63, min_periods=20)`; non-positive ratios become NaN
- `forward_return` — `close.shift(-label_horizon) / close - 1`
- `label_date` — `index.shift(-label_horizon)` (date when the label becomes known)

Rows with all features NaN are dropped; `inf`/`-inf` become NaN.

**Model artifact endpoints:**

- `GET /api/ml-models` — summary list
- `GET /api/ml-models/{id_or_name}` — full record including plain-JSON artifact state
- `DELETE /api/ml-models/{id_or_name}` — `{ok: true}` or 404
- MCP equivalents: `list_ml_models`, `get_ml_model`, resource `heimdall://ml-models`

Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel are supported. No pickle,
tree/boosted/MLP estimators or external model server.

---

## 3. Strategy Console runtime

### 3.1 Contract and snapshot

```python
def on_rebalance(snapshot):
    # snapshot.as_of: datetime.date (signal day N)
    # snapshot.bars: Mapping[str, pd.DataFrame] sliced through as_of inclusive
    return {"RY.ca": 0.5, "BMO.ca": 0.5}   # plain dict[str, float] target weights
```

- **Required callable:** `on_rebalance(snapshot)`. Missing/non-callable raises `StrategyRunError`.
- **Return type:** must be a plain `dict`; returning a list/Series/other type raises
  `StrategyRunError` (`weights.to_dict()` if coming from a Series). Omitted symbols mean weight 0;
  `{}` is valid and means 100% cash.
- **Errors:** exceptions raised inside `on_rebalance` are wrapped in `StrategyRunError` with the
  failing date and exception type.
- **Weight semantics:** positive = long, negative = short; weights are target fractions of NAV
  and need not sum to 1. Gross = `sum(abs(weights))`. Accounting scales/clamps gross to Settings
  `max_gross_leverage` and reserves `min_cash_pct` (default 2%) as a free-cash floor. Equity orders
  trade whole shares and futures trade integer contracts. Shorts post restricted collateral
  (default 102% of short market value), accrue borrow fees and pay short dividends.
- **Timing:** signal computed from data through close of day N executes at day N+1 close auction
  proxy; first realized return is N+1 → N+2. Weekly/monthly `REBALANCE_FREQUENCY` calls
  `on_rebalance` only on period-start decision days (first trading day of each new week/month);
  other days carry prior target weights unchanged at zero turnover/new cost.
- **`snapshot.bars`:** a lazy `Mapping` (`LazyBars`) supporting `.keys()`, `.values()`,
  `.items()`, `[symbol]`, `in`, `len()` and iteration. Each symbol's DataFrame is sliced on first
  access to rows up to and including `as_of`; treat frames as read-only.
- **`snapshot.bars[symbol]` columns:**
  - Normalized `DatetimeIndex` of daily dates.
  - `open`, `high`, `low`, `close` — CAPITAL-adjusted signal prices (`adj_*` when available,
    otherwise raw values); split-continuous.
  - `volume` (0-filled when missing), `dividend` (0.0-filled), `split_factor`, `split_ratio`.
  - Optional when available: `adj_open`, `adj_high`, `adj_low`, `adj_close`, `turnover`,
    `unadjusted_close`, and futures `open_interest`, `delivery_month`.
  - Accounting/execution uses raw prices plus inferred split factors internally; strategy code
    sees only the adjusted signal frame. Only EOD data exists — no fundamentals, sectors,
    intraday quotes or daily index weights. Guard optional columns before access.
- **Point-in-time membership:** with `universe_index`, `snapshot.bars.keys()` is that day's actual
  point-in-time constituent set. A name that leaves the index disappears from `snapshot.bars`, so
  the strategy stops targeting it and the simulator sells the residual holding at the next T+1
  close. With fixed `symbols`, keys are the configured symbols that have data.
- **No `data` or `plot` in strategies:** those are Research Lab notebook objects; strategy code
  receives only `snapshot` and injected `pd`, `np`, `ml`.
- **Continuous futures aliases:** configure fixed symbols such as `["&ES"]` and return
  `{"&ES": weight}`. Accounting resolves the alias to dated Norgate contracts, selects the
  `futures_contract_offset`-th eligible contract (`0` = front, `1` = next deferred), rolls
  `futures_roll_days_before_expiry` calendar days before expiry/first notice with `futures_roll`
  events, and reads `point_value`/`tick_size`/`initial_margin` from Norgate metadata. Continuous
  aliases are signal-only and not directly routable (`continuous_futures_not_tradable` if
  unresolved). Symbol conventions: `.ca` equities, embedded delisted dates, `&ES` continuous,
  `ES-2026H` dated, `CADUSD/USDCAD` FX, `%FFYE` rates.

### 3.2 Namespace, safe builtins and imports

- **Injected:** `pd` (pandas), `np` (numpy), `ml` (`STRATEGY_ML_API`: same core ML API as
  notebooks without `save_model`; read-only `load_model`/`list_models` available).
- **Safe builtins:**
  - Types: `bool`, `dict`, `float`, `int`, `list`, `set`, `str`, `tuple`, `frozenset`
  - Functional: `abs`, `all`, `any`, `enumerate`, `filter`, `iter`, `len`, `map`, `max`, `min`,
    `next`, `range`, `reversed`, `round`, `sorted`, `sum`, `zip`
  - Introspection: `getattr`, `hasattr`, `isinstance`, `issubclass`, `type`
  - IO/errors: `print`, `Exception`, `ValueError`, `TypeError`, `KeyError`, `IndexError`,
    `AttributeError`, `ZeroDivisionError`, `RuntimeError`, `StopIteration`, `ArithmeticError`
- **Imports:** restricted `__import__` shim allows only module roots `numpy` and `pandas`
  (level 0) for lazy internal operations. Use injected `pd`/`np`; any other import raises
  `ImportError`. No `open`, `eval`, `exec`, file or network access.

### 3.3 Module declarations

| Declaration | Accepted values | Behavior |
|---|---|---|
| `WARMUP_DAYS` | non-negative `int` (not `bool`); invalid/missing → 0 | Calendar days of pre-start history to fetch. Effective lookback = `max(request lookback_days, WARMUP_DAYS, STRATEGY_SETTINGS warmup/lookback)`. If data lacks that much pre-start history, effective start moves to `data_coverage_start + warmup_days` (`diagnostics.warmup.start_adjusted`) and the run errors if that lands on/after `end`. |
| `REBALANCE_FREQUENCY` | `"daily"`, `"weekly"`, `"monthly"` | Natural cadence; in a single-strategy run overrides Settings, in a multi-sleeve book each sleeve keeps its own cadence. Weekly/monthly call `on_rebalance` only on period-start decision days. |
| `STRATEGY_SETTINGS` | literal dict of allowed fields (parsed via `ast.literal_eval`) | Per-run Settings overrides without touching global Settings. Invalid/non-literal/unknown key raises `StrategySettingsError` (`ValueError`). Applied values appear in `diagnostics.strategy_settings_overrides`. |
| Top-level uppercase constants | e.g. `MAX_GROSS_LEVERAGE = 1.2`, `MIN_CASH_PCT = 0.05` | Shorthand equivalent to `STRATEGY_SETTINGS` when the uppercase name matches an allowed field or alias. |

`STRATEGY_SETTINGS` whitelist (exact):

- **Book / cash / leverage:** `base_currency`, `aum`, `rebalance_frequency`, `min_cash_pct`,
  `max_gross_leverage`, `cash_parking_spread`, `financing_spread`, `allow_margin`,
  `auto_repay_margin`, `cash_sweep_enabled`, `short_collateral_ratio`, `short_borrow_bps`,
  `fx_spread_bps`, `default_policy_rate`, `policy_rate_symbols`, `fx_symbols`, `mer_annual`.
- **Execution & filters:** `max_participation_rate`, `adv_window`, `auction_spread_bps`,
  `slippage_bps`, `impact_bps`, `commission_per_share`, `min_commission`, `commission_bps`,
  `futures_commission_per_contract`, `min_price`, `min_adv_dollars`, `carry_residual`,
  `max_residual_calendar_days`, `norgate_max_workers`.
- **Futures & delisting:** `futures_contract_offset`, `futures_roll_days_before_expiry`,
  `delisting_grace_sessions`, `delisting_haircut_bps`.
- **Aliases:** `margin_spread`→`financing_spread`; `initial_capital`/`capital`→`aum`;
  `leverage`/`gross_leverage`/`max_leverage`→`max_gross_leverage`;
  `min_cash`/`cash_floor`→`min_cash_pct`; `frequency`→`rebalance_frequency`.
- **Timing keys:** `warmup`/`warmup_days` (non-negative int), `lookback_days` (non-negative int).

Single-sleeve books apply full allowed overrides to that run only. Multi-sleeve books keep global
book-level execution/cash settings while each sleeve still controls its own cadence and
warmup/lookback declared in code. Non-whitelisted fields (including agent/secret settings) are not
overridable; leverage above 1x warns unless margin and revolver are enabled.

---

## 4. Accounting & optimization

### 4.1 `POST /api/accounting/optimize` (and `/optimize/start`)

Runs walk-forward target-TE sleeve optimization and re-simulates the final blend through the same
ledger accounting engine.

| Field | Type / default | Notes |
|---|---|---|
| `name` | `str \| null` | Optional run label |
| `sleeves` | list (required) | At least one `{name, code, symbols \| universe_index, weight}`; exactly one of `symbols`/`universe_index` per sleeve |
| `start`, `end` | ISO dates | `start < end`; with `split_stage`, must exactly equal the project split window |
| `lookback_days` | `int = 0` | 0–3650 calendar days; combined with `WARMUP_DAYS` and `STRATEGY_SETTINGS` warmup/lookback |
| `rebalance_frequency` | `str \| null` | `daily \| weekly \| monthly`; defaults to Settings/strategy declaration |
| `target_tracking_error` | `float = 0.10` | Annualized ex-ante TE target; `> 0` and `<= 2`. The Risk & Optimization UI sends percent / 100 |
| `bounds` | `{sleeve: [min, max]}` | Per-sleeve allocation bounds; default `[0, 1]`; keys must match sleeve names |
| `allocation_rebalance_frequency` | `str = "monthly"` | `daily \| weekly \| monthly` cadence for re-solving sleeve weights |
| `project_id`, `split_stage` | `str`, `train \| validation \| oos` | Optional project validation; `split_stage` requires `project_id` and exact split dates |

- `max_gross_leverage` and `min_cash_pct` come from Settings (single-sleeve books may override
  them via `STRATEGY_SETTINGS`).
- Synchronous `/optimize` returns `AccountingBacktestResponse`; `/optimize/start` returns
  `{job_id}` and is polled through `GET /api/accounting/jobs/{job_id}`.
- A Validation optimization with `project_id` + `split_stage="validation"` records its run id,
  target TE and allocation frequency on the project for the one-time OOS optimization gate.
- The optimizer objective is annualized ex-ante target tracking error; allocations re-solve at
  `allocation_rebalance_frequency` using only returns strictly before each decision date.

### 4.2 Target-TE walk-forward allocation

- Each sleeve is simulated standalone through the ledger accounting engine to produce its return
  history on the full trading-day calendar.
- The first allocation decision seeds from input sleeve weights clipped to bounds and the gross
  cap. Each decision uses only sleeve returns strictly before `decision_date`; at least 5
  observations are required before solving, otherwise prior weights are kept.
- The solver maximizes expected return (annualized historical mean) subject to forecasted
  annualized ex-ante tracking error `<= target_tracking_error`, per-sleeve bounds and the gross
  leverage cap. It uses daily Ledoit-Wolf shrinkage covariance, finds a minimum-TE feasible
  allocation first, then maximizes return inside the TE budget, falling back to the minimum-risk
  allocation if the budget is infeasible.
- When all sleeves share one index universe, joint covariance includes the index total-return
  benchmark and `te_basis = "benchmark_tracking_error"` (`benchmark_symbol` set). Otherwise it
  falls back to a total-volatility budget with `te_basis = "portfolio_volatility"`.
- Decision target weights execute at T+1 close; the final blended schedule is re-simulated through
  the same ledger engine (whole shares, costs, cash, collateral, futures rolls).

### 4.3 Optimization diagnostics & interpretation

`response.diagnostics.optimization` (also mirrored in `diagnostics.portfolio` for optimized runs)
contains:

| Field | Meaning |
|---|---|
| `solved_sleeve_weights`, `final_sleeve_weights` | Final sleeve weights after the last decision |
| `initial_sleeve_weights` | Seed weights (input weights clipped to bounds/gross cap) |
| `average_sleeve_weights` | Average weights across `weight_history` decisions |
| `target_tracking_error` | Annualized ex-ante TE target from the request |
| `ex_ante_tracking_error` / `_avg` / `_max` | Latest, average and maximum forecasted ex-ante TE across decisions |
| `te_basis`, `benchmark_symbol` | `"benchmark_tracking_error"` with chosen index total-return benchmark, or `"portfolio_volatility"` |
| `ex_post_tracking_error`, `ex_post_benchmark_symbol` | Realized blended-vs-benchmark tracking error from `benchmark.comparison.tracking_error` and `benchmark.symbol` |
| `weight_history` | One row per allocation decision (see below) |
| `sleeve_metrics` | Per-sleeve performance, weight range and fundamental-law diagnostics (see below) |
| `rebalance_count`, `dynamic_allocation`, `allocation_rebalance_frequency`, `execution_timing` | Schedule/run metadata; `execution_timing` is `"signal day T close -> T+1 close"` |

**`weight_history` row fields:** `decision_date`, `execution_date`, `weights`, `weight_changes`,
`ex_ante_tracking_error`, `target_tracking_error`, `te_basis`, `expected_return_annualized`,
`expected_volatility_annualized`, `estimation_start`, `estimation_end`, `estimation_observations`,
`benchmark_symbol`, `reason`.

`reason` is `"solved"`, `"initial_weights"` (seed decision) or `"fallback_previous_weights"`
(fewer than 5 observations or solver fallback).

**`sleeve_metrics` per sleeve:** `final_nav`, `total_return`, `annualized_return`,
`annualized_vol`, `sharpe`, `information_ratio`, `active_return_annualized`,
`active_risk_annualized`, `weight_latest`, `weight_average`, `weight_min`, `weight_max`, plus
approximate/nullable fundamental-law fields `information_coefficient`, `breadth`,
`effective_breadth`, `implied_information_ratio` (computed from signal weights and T+1→T+2
forward close returns).

**Interpretation notes:**

- Ex-ante TE is forward-looking at each decision time from Ledoit-Wolf shrinkage covariance of
  prior sleeve returns. Ex-post TE is realized from the re-simulated blended NAV vs benchmark and
  can differ because of walk-forward weight changes, whole-share execution, costs and cash.
- `diagnostics.portfolio` lists sleeves with `name`, `weight`, `rebalance_days`, `trading_days`
  and `empty_weight_days`; top-level `diagnostics.warmup` and `diagnostics.execution_capacity`
  explain start adjustments and capacity limits.

### 4.4 Backend optimization helpers

- **Ledoit-Wolf shrinkage covariance:** daily covariance of sleeve returns shrunk toward a
  scaled-identity target; requires at least 2 observations.
- **Target-TE solver:** takes a daily covariance matrix and annualizes internally; maximizes
  expected return subject to annualized ex-ante TE `<=` target, per-sleeve bounds and gross
  leverage cap. When a benchmark name is supplied, the covariance matrix must include the
  benchmark row/column and active weights are `[w_sleeves, -1]`. Solves minimum-TE feasible point
  first, then return maximization, falling back to minimum-risk allocation.
- **`active_tracking_error_annualized`:** computes `sqrt(active' covariance active) * sqrt(252)`;
  benchmark-relative when `benchmark_name` is given, otherwise total portfolio volatility.

These are backend Python helpers used by the engine/API, not notebook or strategy sandbox objects.

---

## 5. Platform, settings, exports & MCP

### 5.1 Accounting backtest & portfolio endpoints

- `POST /api/accounting/backtest/run` or `/backtest/start`
  - Request: `name?`, `code`, exactly one of `symbols` or `universe_index`, `start`, `end`,
    `lookback_days` (0–3650), `rebalance_frequency` (`daily|weekly|monthly|null`), `project_id?`,
    `split_stage?` (`train|validation|oos`).
- `POST /api/accounting/portfolio/run` or `/portfolio/start`
  - Request: `name?`, `sleeves [{name, code, symbols | universe_index, weight}]`, `start`, `end`,
    `lookback_days`, `rebalance_frequency`, `project_id?`, `split_stage?`.
- `GET /api/accounting/jobs/{job_id}` — `{status, completed, total, phase, result, error}`.

`/run` paths return `AccountingBacktestResponse` synchronously; `/start` paths return `{job_id}`.
Project split/OOS validation is identical on both paths. A successful run persists its `run_id`
and replaces the previous latest run artifacts; there is no run-history archive. Portfolio OOS on
a frozen project uses the saved layered portfolio and skips optimization (fixed-layer route).

### 5.2 Accounting response & diagnostics

`AccountingBacktestResponse` fields:

- Identity: `ok`, `error`, `run_id`.
- Series & metrics: `nav [{date, nav}]`, `returns [{date, return}]`, `summary` (return/risk
  metrics; stored run summary also adds `ledger_balanced` and `cost_totals`), `benchmark`
  (`symbol`, metrics, `comparison`), `cost_totals`.
- Execution detail: `fills`, `rejected` (payload caps at 500), `events` (caps at 500),
  `exposure`, `cash_by_currency`.
- Ledger: `trial_balance`, `accounting_identity`.
- `diagnostics`: `strategy_runner`, `warmup`, `strategy_settings_overrides`,
  `execution_capacity`, `futures_rolls`, `benchmark`/`benchmark_error`,
  `policy_rate_symbols_used`/`missing`, `fx_symbols_used`, `portfolio`, `optimization`.

Key diagnostics:

- `strategy_runner`: `elapsed_seconds`, `total_rebalance_days`, `empty_weight_days`,
  `effective_lookback_days`.
- `warmup`: `requested_start`, `effective_start`, `data_coverage_start`, `warmup_days`,
  `start_adjusted` (plus per-sleeve details for multi-sleeve runs).
- `execution_capacity`: `avg_gross_exposure_pct_nav`, `max_gross_exposure_pct_nav`,
  `avg_cash_pct_nav`, `orders_capped`, `residual_orders_expired`,
  `below_min_adv_rejections`, `capacity_limited`.
- `portfolio`: per-sleeve `name`, `weight`, `rebalance_days`, `trading_days`,
  `empty_weight_days` plus optimization metadata when optimized; optimized runs also expose
  `diagnostics.optimization`.
- `strategy_settings_overrides` reports applied `STRATEGY_SETTINGS` per sleeve; `futures_rolls`
  summarizes roll schedule/events.

### 5.3 Result reads & exports

- `GET /api/accounting/runs/{run_id}` — stored run with request, settings, summary, diagnostics
  and result.
- `GET /api/accounting/runs/{run_id}/holdings?date=YYYY-MM-DD` — daily holdings, cash and margin
  snapshot (date optional; defaults to latest date in run).
- `GET /api/accounting/runs/{run_id}/ledger?date_from=&date_to=&account=&page=1&page_size=100` —
  paginated ledger entries/postings (`page_size` 1–500).
- `GET /api/accounting/runs/{run_id}/events` — ledger/event timeline.
- `GET /api/accounting/runs/{run_id}/trades` — fills and rejected orders.
- `GET /api/accounting/runs/{run_id}/export?format=csv|excel|pdf&template=board_review|ic_pack|fact_sheet`
  - `csv`: zipped CSV bundle (summary, NAV, returns, exposure, holdings, cash, events, fills,
    rejected, ledger, trial balance, benchmark).
  - `excel`: multi-sheet workbook.
  - `pdf`: `board_review` (default, 10 pages), `ic_pack` (4 pages) or `fact_sheet` (1 page).

Only the latest run is stored; each new successful accounting run replaces previous artifacts, so
export reports you want to keep.

### 5.4 Capabilities & accounting books

- `GET /api/accounting/capabilities` — read-only Norgate subscription/trial probe; returns
  `{connected, error}` instead of failing when NDU is unavailable.
- `GET /api/accounting/books` — list persisted ledger books; returns `[]` when no accounting
  database exists.
- `GET /api/accounting/books/{book_id}/trial-balance` — `{book_id, base_currency, balanced,
  total_debit, total_credit, rows [{account, account_type, debit, credit}], equity_and_earnings,
  entries}`; 404 for no books or unknown `book_id`.

### 5.5 Settings endpoints & defaults

- `GET /api/settings` — current `EngineSettings`.
- `PUT /api/settings` — replace `EngineSettings` JSON; persisted to `backend/data/settings.json`.
- `GET /api/settings/risk-free-rate-status` — whether synced historical short-rate series drives
  Sharpe/Sortino and financing or the flat fallback is used.

Key defaults:

- Portfolio/cash: `base_currency` CAD, `aum` 10,000,000, `rebalance_frequency` daily,
  `min_cash_pct` 0.02, `max_gross_leverage` 1.0, `allow_margin` true, `allow_revolver` true,
  `auto_repay_margin` true, `cash_sweep_enabled` true, `short_collateral_ratio` 1.02,
  `short_borrow_bps` 30, `cash_parking_spread` 0, `financing_spread` 0.01,
  `collateral_haircut` 1.02, `fx_spread_bps` 5.
- Execution/filters: `max_participation_rate` 0.03, `adv_window` 30, `auction_spread_bps` 2,
  `slippage_bps` 5, `impact_bps` 5, `commission_per_share` 0.005, `min_commission` 1,
  `commission_bps` 1, `futures_commission_per_contract` 2.5, `min_price` 1,
  `min_adv_dollars` 1,000,000, `carry_residual` true, `max_residual_calendar_days` 5.
- Financing/futures/delisting/data: `mer_annual` 0.01, `risk_free_rate` 0,
  `default_policy_rate` 0, `policy_rate_symbols {}`, `fx_symbols {}`,
  `futures_contract_offset` 0, `futures_roll_days_before_expiry` 5,
  `delisting_grace_sessions` 5, `delisting_haircut_bps` 1000, `norgate_max_workers` 12,
  `margin_mode` institutional.

Per-run overrides live in strategy `STRATEGY_SETTINGS` and never modify global Settings. Leverage
above 1x needs both margin and revolver enabled.

### 5.6 MCP tools, resources & transports

**Default transport:** stdio — `python -m app.mcp` from `backend/` or
`docker compose exec -T backend python -m app.mcp`. **Optional HTTP:** streamable HTTP at `/mcp`
requires `HEIMDALL_MCP_ENABLE=true` and bearer token `HEIMDALL_MCP_TOKEN`.

**Read tools (always on):**

`list_strategies`, `get_strategy`, `list_portfolios`, `get_portfolio`, `list_projects`,
`get_project`, `list_ml_models`, `get_ml_model`, `get_settings`, `get_data_coverage`,
`list_universes`, `search_symbols`, `run_accounting_backtest`, `get_latest_accounting_run`,
`get_accounting_holdings`, `get_accounting_ledger`, `get_accounting_events`,
`export_accounting_fact_sheet`.

- `run_accounting_backtest(code, start, end, symbols=None, universe_index=None, lookback_days=0,
  rebalance_frequency=None, name=None, project_id=None, split_stage=None)` — runs the ledger-backed
  accounting backtest synchronously, persists latest run, enforces project/OOS rules. Returns
  `{ok, run_id, summary, benchmark, diagnostics, fills_count, rejected_count, events_count}` or
  `{ok: false, error, error_code}`.
- `get_latest_accounting_run()` — metadata, summary, diagnostics, trimmed result summary.
- `get_accounting_holdings(date=None)` — latest run holdings/cash/margin snapshot.
- `get_accounting_ledger(date_from=None, date_to=None, account=None, page=1, page_size=100)` —
  paginated ledger.
- `get_accounting_events()` — latest run event timeline.
- `export_accounting_fact_sheet(format="pdf"|"csv"|"excel", template="board_review"|"ic_pack"|"fact_sheet")`
  — base64 payload `{base64, media_type, filename}`.

**Resources:** `heimdall://strategies`, `heimdall://projects`, `heimdall://ml-models`,
`heimdall://settings`, `heimdall://data-coverage`. **Prompt:** `summarize-strategy(code)`.

**Opt-in write tools** (`HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`): `save_strategy`,
`update_strategy`, `delete_strategy`, `create_project`, `update_project`, `freeze_project`,
`deploy_project`, `delete_project`, `update_settings`. Accepted mutations append to
`backend/data/mcp_audit.jsonl`.

**Opt-in live tools** (`HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true`): live reads `get_live_account`,
`get_live_ex_ante_risk`, `get_live_ex_post_performance`, `get_live_blotter`; staging/action tools
`preview_rebalance`, `list_pending_actions`, `cancel_all_orders`. `preview_rebalance` only stages
a pending action for human confirmation in `/live` or Pending Confirmations (expires after 24h).
`cancel_all_orders` is remove-only, audited and requires confirmation. No MCP tool can place,
modify or submit orders.

### 5.7 Project split / OOS gates

- Project dates are set at creation and immutable; `project_id` + `split_stage` requires request
  `start`/`end` to match that split window exactly.
- While a project is building, accounting requests ending on or after `oos.start` are rejected;
  notebooks and the data explorer are capped at Validation end while building and while frozen
  before OOS evaluation.
- After freeze, only the one-time OOS test on the linked saved layered portfolio via
  `/api/accounting/portfolio/*` is allowed. One successful run records `oos_evaluated=true` (no
  reset) and unlocks deploy.
- Strategy OOS and optimization OOS are rejected on wrong routes. An optimize OOS request also
  requires a recorded Validation optimization on the project and must match the recorded
  `target_tracking_error` and `allocation_rebalance_frequency` exactly.
- A frozen project locks linked notebooks, strategies and portfolios (read-only, 409 on
  edits/deletes). Fixed-layer Portfolio & Layers OOS skips optimization.

---

## 6. Best practices

### 6.1 No lookahead by construction

- Use only `snapshot.bars`, sliced through `snapshot.as_of` inclusive; never hardcode future dates
  or external data.
- Timing is signal day N → execute at N+1 close → first realized return N+1 → N+2. Weekly/monthly
  calls `on_rebalance` only on period-start decision days.
- Keep `on_rebalance` a pure function of `snapshot` plus constant declarations; avoid mutable
  module-level caches across dates.
- In ML research fit only on Train with `label_date <= train_end`; tune on Validation; OOS is
  one-time after freeze.

### 6.2 Slice first, then transform

- Bound the lookback window before pandas transforms: `closes.tail(61).pct_change()` beats
  `pct_change` over full history.
- In hot per-symbol loops convert once with `.to_numpy(dtype=float)` and use `np.diff`/`np.mean`/
  `np.std`.
- Chained pandas calls (`.tail().pct_change().dropna().std()/.ewm()`) pay per-call overhead
  regardless of window size — often 15–45x slower.
- Match `ddof`: pandas `Series.std()` uses `ddof=1`; `numpy.std()` defaults to `ddof=0`. Pass
  `ddof=1` explicitly when porting.
- For EMA/Wilder smoothing, a small bounded Python loop over the last 60–100 values is cheap.

```python
# Fast bounded NumPy pattern inside on_rebalance.
def on_rebalance(snapshot):
    vols = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < 61:
            continue
        close = bars["close"].to_numpy(dtype=float)[-61:]
        rets = close[1:] / close[:-1] - 1.0
        vols[sym] = float(np.std(rets, ddof=1))
    ranked = sorted(vols, key=lambda s: vols[s])
    if not ranked:
        return {}
    top = ranked[:10]
    weight = 1.0 / len(top)
    return {s: weight for s in top}
```

### 6.3 Declare warmup honestly

- `WARMUP_DAYS` is calendar days: multiply trading-day lookbacks by ~1.45 plus a holiday buffer
  (60 trading ≈ 100; 200 ≈ 300–320; 252+21 skip ≈ 400).
- Effective lookback = `max(request lookback_days, WARMUP_DAYS, STRATEGY_SETTINGS warmup/lookback)`.
  Declaring less than your signal needs produces empty-weight days.
- If data lacks requested pre-start history the run shifts effective start to
  `data_coverage_start + warmup_days` (`diagnostics.warmup.start_adjusted`) and errors if that
  lands on/after end.
- Returning `{}` is valid 100% cash / cash parking; check
  `diagnostics.strategy_runner.empty_weight_days` and raise warmup or move start later.

### 6.4 Match rebalance cadence to the signal

- `REBALANCE_FREQUENCY = "monthly"` calls `on_rebalance` only on the first trading day of each
  month — roughly 21x fewer calls than daily.
- Slow signals (12-1 momentum, 200-day trend, monthly ML) belong on monthly; medium signals
  weekly; fast-decaying reversal/oscillators/daily-reset only on daily.
- Off days carry prior target weights with zero turnover/new cost; declaring cadence in code
  makes it travel with saved strategies and sleeves.

### 6.5 Whole-share accounting & capacity

- Target weights are intentions; accounting trades whole shares / integer futures contracts.
  Small positions and high-priced shares round.
- Settings filters apply to opening/increasing orders: point-in-time membership, `min_price`,
  `min_adv_dollars` and `max_participation_rate` of trailing ADV. Excess clips to residuals until
  `max_residual_calendar_days` or is dropped if carry is off.
- Targets are scaled to `max_gross_leverage` and reserve `min_cash_pct` (default 2%) free-cash
  floor; leverage >1x needs margin + revolver enabled.
- Shorts post restricted collateral (default 102% of short market value), accrue borrow fees and
  pay short dividends. Costs/spreads/slippage/MER/financing come from Settings, not weights.
- A flat or under-invested result on small caps often reflects capacity/rejections, not a missing
  signal — inspect Rejections & Execution Exceptions and `diagnostics.execution_capacity`.

### 6.6 Point-in-time membership & data hygiene

- Prefer a point-in-time index universe over hardcoded tickers; `snapshot.bars.keys()` is that
  day's actual constituent set, avoiding survivorship bias.
- A departed name disappears from `snapshot.bars`; the simulator sells the residual holding at the
  next T+1 close.
- Guard `len(bars)` and NaN/zero prices/volumes before dividing; skip names with missing/empty/
  stale data or optional columns rather than crashing a day.
- Strategy snapshots contain EOD OHLCV/dividend/split/futures columns only — no fundamentals,
  sectors, intraday quotes or daily index weights.
- Notebook `data.bars(adjusted=False)` is raw OHLC plus `adj_*`; `adjusted=True` swaps OHLC to
  adjusted and adds `close_raw`. Strategy snapshot OHLC is already CAPITAL-adjusted for signals.

### 6.7 ML discipline

- Train in a notebook on Train, evaluate on Validation, save the feature spec/scaler/coefficients
  with `ml.save_model`, and load read-only with `ml.load_model` in strategies.
- Loaded artifacts reject `.fit(...)` with `RuntimeError`; create a new `CrossSectionalModel` to
  retrain (save with `overwrite=True` or a new name).
- Keep `feature_windows`, `label_horizon`, `include_volume` and adjusted-bar conventions identical
  between notebook training and strategy panel building.
- Bound history before `ml.build_panel` (e.g. last 360 rows/symbol, at least 130 rows) and use
  monthly cadence for expensive refits.
- Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel can be saved; artifacts
  are plain JSON, no pickle or external model server.
- `ml.save_model` exists only in notebooks while the project is building; the strategy sandbox
  provides `load_model`/`list_models` read-only.

### 6.8 Optimization discipline

- `target_tracking_error` is an annualized ex-ante TE budget; the UI sends percent / 100. Bounds
  keys must match sleeve names.
- The first allocation decision seeds from input sleeve weights; each later decision uses only
  sleeve returns strictly before its `decision_date` and needs at least 5 observations before
  solving.
- Read `weight_history.reason` to see whether a decision was solved, seeded as `initial_weights`
  or fell back to previous weights.
- Compare `target_tracking_error`, ex-ante TE (latest/average/maximum) and
  `ex_post_tracking_error`; check `te_basis` to know whether the budget was benchmark-relative or
  total-volatility.
- Run Validation optimization with `project_id` + `split_stage="validation"` to record target TE
  and allocation frequency required for the one-time OOS optimization route.

### 6.9 Memory, runtime & limits

- Large universe + daily rebalance is the worst case: bound lookbacks, use raw NumPy, lower
  cadence if the signal allows, and raise Settings `norgate_max_workers` for large loads.
- Strategy deadline is wall-clock checked between rebalance days; background jobs are polled with
  a ceiling and global concurrency capped (`HEIMDALL_MAX_CONCURRENT_JOBS` default 2).
- There is no hard kill of a single hung `on_rebalance` call — avoid unbounded loops and giant
  allocations.
- Notebook tables cap at 200 rows and stdout at 30,000 chars; data objects call live Norgate per
  cell (no disk cache), so keep iteration ranges/symbol counts sensible.
- Each successful accounting run replaces the previous latest run artifacts; export reports you
  want to keep.

---

## 7. Worked examples

Each snippet uses only injected objects and safe builtins. In notebooks, no `import` statements.

### R1 — Explore a symbol, columns and chart (Research Lab notebook)

```python
# Research Lab notebook — uses only injected data, plot and safe builtins.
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

plot(bars["adj_close"], title="RY.ca adjusted close")
```

Notes: explicit dates beyond the project data cap raise `PermissionError`; omit `end` to
auto-clamp. With `adjusted=True`, OHLC become CAPITAL-adjusted and `close_raw` keeps raw close.

### R2 — Point-in-time members, changes and a bounded universe (notebook)

```python
# Point-in-time index constituents and membership changes (notebook).
START, END = "2025-06-02", "2026-03-04"

details = data.index_details("S&P TSX 60", as_of=END, start=START, end=END)
print("Roster:", details["roster_count"], "Members:", details["member_count"])
ch = details["changes"]
if ch is not None:
    print("Added:", ch["added_count"], "Removed:", ch["removed_count"])
    print("Sample removals:", ch["removed"][:3])

symbols = [m["symbol"] for m in details["members"]][:15]
bars = {}
for sym in symbols:
    try:
        bars[sym] = data.bars(sym, start=START, end=END, adjusted=True)
    except KeyError:
        pass

print("Loaded", len(bars), "symbols")
summary = {}
for sym, df in bars.items():
    close = df["close"]
    summary[sym] = float(close.iloc[-1] / close.iloc[0] - 1.0)
print(sorted(summary.items(), key=lambda kv: kv[1], reverse=True)[:5])
```

Notes: `as_of` gives point-in-time constituents; unknown index raises `KeyError`. `try/except
KeyError` skips symbols with no Norgate history in range. Under a project cap, explicit dates
past Validation end raise `PermissionError`.

### M1 — Build a panel, fit, evaluate and save a model (notebook)

```python
# Notebook cell: Train -> Validation research; OOS stays hidden until freeze/OOS evaluation.
UNIVERSE = "S&P TSX 60"
TRAIN_START, TRAIN_END = "2025-06-02", "2026-03-04"
VAL_START, VAL_END = "2026-03-05", "2026-07-21"

details = data.index_details(UNIVERSE, as_of=VAL_END)
symbols = [m["symbol"] for m in details["members"]][:20]

bars = {}
for sym in symbols:
    try:
        bars[sym] = data.bars(sym, start=TRAIN_START, end=VAL_END, adjusted=True)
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
    "tsx_ridge_21d",
    model,
    description="Ridge on 5/21/63 features fitted on Train",
    metrics=val_metrics,
)
print(summary["id"], summary["model_type"], summary["n_features"])
```

Notes: `fit(..., train_end=TRAIN_END)` excludes labels whose `label_date` spills past Train end.
`ml.save_model` is notebook-only while the project is building; duplicate names raise `ValueError`
unless `overwrite=True`. Tune on Validation only; OOS stays hidden until freeze and the one-time
OOS evaluation.

### M2 — Load a saved model read-only and score a panel (notebook)

```python
# Notebook cell: list saved artifacts and load one read-only (by name or id).
saved = ml.list_models()
print([(m["name"], m["model_type"], m["n_features"]) for m in saved])

loaded = ml.load_model("tsx_ridge_21d")
print("Features:", loaded.feature_columns_)
print("Label column:", loaded.label_column)

END = "2026-07-21"
details = data.index_details("S&P TSX 60", as_of=END)
symbols = [m["symbol"] for m in details["members"]][:10]
bars = {}
for sym in symbols:
    try:
        bars[sym] = data.bars(sym, start="2025-06-02", end=END, adjusted=True)
    except KeyError:
        pass

panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print(loaded.weights(panel, as_of=END, top_n=5, gross=1.0))

# loaded.fit(panel) raises RuntimeError: saved artifacts are read-only.
# To retrain, create a new ml.CrossSectionalModel(...) and save under a new name or overwrite=True.
```

Notes: `load_model` raises `KeyError` if the id/name does not exist. Match `feature_windows`,
`label_horizon`, `include_volume` and bar adjustment conventions to how the artifact was trained.
Loaded models support `predict_scores` / `weights` / `evaluate`; `.fit` raises `RuntimeError`.

### S1 — Equal-weight point-in-time index portfolio (monthly beta core)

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

Choose the point-in-time index universe (e.g. S&P TSX 60) and save as Beta Fund when this is the
passive core. Whole-share rounding, the 2% cash floor and price/ADV filters can leave small
residual cash/exposure differences.

### S2 — Cross-sectional momentum (3-month, top-N)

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

`WARMUP_DAYS` is calendar days; 150 gives buffer for ~64 trading days plus holidays. For a stricter
12-1 momentum, skip the most recent month (e.g. 252-day lookback, 21-day skip) and raise
`WARMUP_DAYS` (~400). Monthly cadence calls `on_rebalance` ~21x fewer times than daily.

### S3 — Short-term mean reversion (5-day reversal, weekly)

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

Sorted ascending selects the biggest recent losers; use `reverse=True` for momentum. Weekly
cadence reduces strategy calls ~5x vs daily while still reacting to a 5-day signal. Returning `{}`
when no name has enough history is valid 100% cash.

### S4 — Load a saved ML model read-only in a strategy

```python
# Strategy Console: score the current cross-section with a frozen notebook-trained model.
MODEL_NAME = "tsx_ridge_21d"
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

The strategy sandbox exposes `ml.load_model` and `ml.list_models` read-only — there is no
`ml.save_model` in strategy code. Keep `feature_windows`/`label_horizon`/`include_volume` aligned
with the saved model's `feature_columns_`. Loaded models reject `.fit(...)` with `RuntimeError`.

### S5 — Continuous futures &ES trend with auto roll

```python
# Trade continuous &ES via a 200-day trend filter; engine picks/rolls dated contract.
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
STRATEGY_SETTINGS = {
    "futures_contract_offset": 0,          # 0 = front, 1 = next deferred
    "futures_roll_days_before_expiry": 5,  # roll before expiry/first notice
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

Configure the strategy universe as fixed symbols `["&ES"]`. The continuous alias is signal-only:
accounting resolves dated Norgate contracts, sizes with `point_value`, rolls with `futures_roll`
events and per-contract margin. Routing a continuous alias directly is rejected with
`continuous_futures_not_tradable`. Set `futures_contract_offset=1` for the next deferred contract.

### S6 — Per-run STRATEGY_SETTINGS and price/ADV screen

```python
# Monthly equal weight after a simple price/ADV screen; overrides apply to this run only.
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
        if len(bars) < 30 or "volume" not in bars.columns:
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

`STRATEGY_SETTINGS` must be a literal dict parsed without executing code; unknown keys raise
`StrategySettingsError`. In multi-sleeve books, global book execution/cash settings stay global;
each sleeve controls its own cadence and warmup/lookback declared in code. Settings-level price/ADV
filters and ADV caps also apply to opening orders; inspect rejections and
`diagnostics.execution_capacity` if names are being clipped.

### A1 — Accounting backtest job, result read and export (API)

```text
POST /api/accounting/backtest/start
Content-Type: application/json

{
  "name": "Momentum validation",
  "code": "def on_rebalance(snapshot):\n    ...",
  "universe_index": "S&P TSX 60",
  "start": "2025-06-02",
  "end": "2026-03-04",
  "project_id": "<project-id>",
  "split_stage": "train"
}

GET /api/accounting/jobs/{job_id}
GET /api/accounting/runs/{run_id}
GET /api/accounting/runs/{run_id}/export?format=pdf&template=board_review
```

Provide exactly one of `symbols` or `universe_index`; with `split_stage` request dates must exactly
equal that project split window. Use `/run` for synchronous response or `/start` for a `{job_id}`.
Only the latest run is stored; PDF templates are `board_review`, `ic_pack`, `fact_sheet`.

### O1 — Target-TE optimize request (Validation)

```text
POST /api/accounting/optimize
Content-Type: application/json

{
  "name": "Layered portfolio validation optimization",
  "sleeves": [
    {
      "name": "Alpha Momentum",
      "code": "def on_rebalance(snapshot):\n    ...",
      "universe_index": "S&P TSX 60",
      "weight": 0.6
    },
    {
      "name": "Beta Core",
      "code": "def on_rebalance(snapshot):\n    ...",
      "universe_index": "S&P TSX 60",
      "weight": 0.4
    }
  ],
  "start": "2026-03-05",
  "end": "2026-07-21",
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

Replace placeholder code strings; bounds keys must match sleeve names. `max_gross_leverage` and
`min_cash_pct` come from Settings (or single-sleeve `STRATEGY_SETTINGS`). `target_tracking_error`
is annualized ex-ante TE; the UI sends percent / 100. Use `/optimize/start` to get a `job_id` and
poll `GET /api/accounting/jobs/{job_id}`. Validation optimization with `project_id` +
`split_stage="validation"` records its target TE and allocation frequency for the one-time OOS
optimization path. Allocations re-solve at `allocation_rebalance_frequency` using returns strictly
before each decision date; they execute T+1 close and the final blend is re-simulated.

### O2 — Interpret optimization diagnostics: weight history and TE

```python
# resp is the JSON body returned by POST /api/accounting/optimize.
opt = resp["diagnostics"]["optimization"]

print("target:", opt["target_tracking_error"],
      "ex-ante avg/max:", opt["ex_ante_tracking_error_avg"],
      opt["ex_ante_tracking_error_max"],
      "ex-post:", opt.get("ex_post_tracking_error"))
print("basis:", opt["te_basis"],
      "benchmark:", opt.get("benchmark_symbol"),
      "ex-post benchmark:", opt.get("ex_post_benchmark_symbol"))

for row in opt["weight_history"]:
    print(row["decision_date"], "->", row["execution_date"],
          row["reason"], row["weights"],
          "TE:", row["ex_ante_tracking_error"],
          "obs:", row["estimation_observations"],
          row["te_basis"])

for name, m in opt["sleeve_metrics"].items():
    print(name, "weight:", m["weight_latest"],
          "Sharpe:", m["sharpe"],
          "IR:", m["information_ratio"],
          "active risk:", m["active_risk_annualized"])
```

- `weight_history.reason` is `"solved"`, `"initial_weights"` (first seed decision) or
  `"fallback_previous_weights"` (fewer than 5 observations or solver fallback). Each row also
  carries `weight_changes`, `expected_return_annualized`, `expected_volatility_annualized`,
  `estimation_start`/`end`, `benchmark_symbol` and `target_tracking_error`.
- Ex-ante TE is forecast at decision time using daily Ledoit-Wolf shrinkage covariance from sleeve
  returns strictly before `decision_date`. `te_basis` is `"benchmark_tracking_error"` when all
  sleeves share one index universe (joint covariance includes the index total-return benchmark),
  else `"portfolio_volatility"`.
- `ex_post_tracking_error` is realized blended-vs-benchmark TE from
  `benchmark.comparison.tracking_error`; `ex_post_benchmark_symbol` is `benchmark.symbol`. It can
  differ from the ex-ante target because weights update walk-forward and execution uses whole
  shares, costs and cash.
- `sleeve_metrics` also includes `final_nav`, `total_return`, `annualized_return`/`vol`,
  `weight_average`/`min`/`max`, `active_return_annualized` and approximate fundamental-law
  diagnostics `information_coefficient`, `breadth`, `effective_breadth`,
  `implied_information_ratio`.

---

## 8. Gotchas & failure modes

| Symptom | Cause | Fix |
|---|---|---|
| `NameError: name 'data' is not defined` in Strategy Console | `data` helpers exist only in Research Lab notebooks; strategies receive `snapshot.bars` only | Do data research in Research Lab; use `snapshot.bars` inside `on_rebalance` |
| `ImportError: imports are not allowed …` / `KeyError: '__import__'` | Arbitrary imports are blocked; notebook builtins have no `__import__`; strategy shim permits only `numpy`/`pandas` roots for lazy internal ops | Use injected `pd`, `np`, `data`, `ml`, `plot`; no `requests`/`os`/`math`/import statements |
| `AttributeError` / `KeyError` on an optional column | Optional columns depend on asset class and vendor data (`volume`, `adj_*`, `turnover`, `open_interest`, `delivery_month`) | Guard column presence with `if "volume" in df.columns` and skip symbols lacking required data |
| `PermissionError: … beyond the current project data limit …` | Notebook/explorer data is capped at Validation end while building and while frozen before `oos_evaluated` | Use dates on or before Validation end while building; complete freeze and the one-time OOS evaluation for normal inspection |
| Requested dates do not match project validation window | `project_id` + `split_stage` requires request dates to equal that split window exactly | Use exact project split dates from `GET /api/projects/{id}`, or omit `split_stage` for dates ending before OOS start while building |
| Backtest starts later than requested / Warmup start adjusted | `WARMUP_DAYS` asks for more pre-start history than data covers; effective start shifts to `data_coverage_start + warmup` | Lower `WARMUP_DAYS`, choose later start or wider end; check `diagnostics.warmup` |
| Run errors: not enough price history for warmup | After warmup resolution effective start is on/after requested end | Widen date range, move start later, or reduce `WARMUP_DAYS`/`lookback_days` |
| Flat / low-exposure result with capacity limited banner | Whole-share rounding, ADV participation cap, residual expiry, min price/ADV filters, or illiquid small caps at large AUM | Check Rejections & Execution Exceptions and `diagnostics.execution_capacity`; adjust AUM, filters, universe or residual carry |
| `on_rebalance` returns a Series/list and run fails | Contract requires plain `dict[str, float]` | Return `weights.to_dict()` or construct a dict |
| `RuntimeError: Loaded ML model artifacts are read-only; create a new CrossSectionalModel to retrain.` | Calling `.fit()` on a model returned by `ml.load_model` | Train a new `ml.CrossSectionalModel` in Research Lab; loaded artifacts support `predict_scores`/`weights`/`evaluate` |
| `ml.save_model` missing in strategy or frozen notebook | Strategy sandbox never exposes `save_model`; frozen/deployed project notebooks use the read-only ML namespace | Train and save while project is building; use `ml.load_model` read-only in strategy code |
| Notebook `df["close"]` differs from strategy `snapshot.bars[sym]["close"]` | `data.bars(adjusted=False)` returns raw OHLC plus `adj_*`; strategy snapshot OHLC is CAPITAL-adjusted | Use `adjusted=True` in notebooks (or `adj_close`) when matching strategy signal prices |
| Continuous `&ES` errors / `continuous_futures_not_tradable` | Missing futures contract list/entitlement, alias typo, or routing a continuous alias directly where only dated contracts are routable | Use fixed symbols `["&ES"]` in strategy universe, ensure futures entitlement, configure `futures_contract_offset`/roll days; accounting resolves rolls |
| OOS optimization rejected: run a Validation optimization first or match recorded settings | Frozen optimize OOS request requires a recorded Validation optimization on the project and must match its recorded `target_tracking_error` and `allocation_rebalance_frequency` | Run optimize on Validation window while building with `project_id` + `split_stage="validation"`; for OOS pass exact recorded values, or use fixed-layer one-time OOS in Portfolio & Layers |
| Project dates return 409 / no unfreeze | Dates are immutable at creation; freeze/deploy are irreversible; there is no OOS reset | Choose dates carefully at creation; create a new project if different splits are needed |
| Strategy run slow or hitting deadline | Large universe + daily cadence + chained pandas transforms per symbol per day, or an unbounded loop inside `on_rebalance` | Bound lookback windows, convert once to NumPy, lower `REBALANCE_FREQUENCY` if signal allows, raise `norgate_max_workers`, avoid unbounded loops/allocations |

---

## 9. Source pointers

| Area | Primary source files |
|---|---|
| Research notebook runtime, DataAPI, plot, safe builtins, kernel | `backend/app/research/notebook.py`, `backend/app/api/research.py` |
| ML helpers, models, artifact storage | `backend/app/research/ml_framework.py`, `backend/app/core/ml_model_store.py`, `backend/app/api/ml_models.py` |
| Strategy compile/runtime, snapshot, declarations | `backend/app/engine/runner.py`, `backend/app/engine/strategy.py`, `backend/app/core/strategy_overrides.py` |
| Accounting simulation, optimizer, diagnostics | `backend/app/accounting/service.py`, `backend/app/analytics/optimizer.py`, `backend/app/analytics/ex_ante.py` |
| Accounting REST API, jobs, results, exports | `backend/app/api/accounting.py`, `backend/app/accounting/run_store.py`, `backend/app/accounting/reporting.py` |
| Settings defaults and risk-free-rate status | `backend/app/core/settings_store.py`, `backend/app/api/settings.py` |
| Project splits, lifecycle and OOS gates | `backend/app/core/project_store.py`, `backend/app/core/date_splits.py` |
| MCP read/write/live tools, resources, transports | `backend/app/mcp/tools_read.py`, `backend/app/mcp/tools_write.py`, `backend/app/mcp/tools_live.py`, `backend/app/mcp/server.py` |
| Norgate bars, adjusted columns, instrument metadata | `backend/app/data/norgate_live_source.py` |
