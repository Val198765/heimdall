# AI / ML Research Framework

Heimdall has a lightweight, dependency-free (NumPy/Pandas) research framework for training
cross-sectional models and turning their predictions into portfolio sleeves. It is available in
two places that share the same definitions:

- **Research Lab notebook**: `ml` helper object alongside `pd`, `np`, `data`, `plot`
- **Strategy Console code**: `ml` helper object inside the restricted `on_rebalance` namespace

The framework is deliberately transparent and local: no external model server, no pickle
artifacts, no hidden state. All training happens in-process on data loaded for the run.

## Train / Validation / OOS date splits

Every project stores three ordered, non-overlapping windows in `project.splits`:

| Window | Purpose |
|---|---|
| `train` | Fit models and research features |
| `validation` | Compare variants / tune hyperparameters |
| `oos` | One-time final out-of-sample evaluation |

The exact dates are chosen when creating the project (with a 60/20/20 auto-split helper) and
are **locked afterwards** — no API or UI path can change them. While the project is `building`,
data access is capped at Validation end (accounting runs, research notebooks and the research
explorer all reject anything reaching `oos.start`), so OOS data is never observable before
freeze. When runs carry `project_id` + `split_stage`, the accounting API validates that the
requested dates match that project's split window.

**Frozen one-time OOS**: OOS data unlocks only after the project is **frozen** (requires at
least one linked alpha fund, exactly one linked beta fund, and a linked layered portfolio). The
one-time OOS test runs only on that saved layered portfolio through the Portfolio & Layers
(`/accounting/portfolio/*`) path — strategy and optimization OOS runs are blocked. A successful
frozen OOS run records `oos_evaluated=true` on the project (run id, kind and a compact summary of
total return/Sharpe/etc.), locks the project as deploy-only, and unlocks deployment to IBKR
paper. There is no reset.

## `ml` API

### Feature panel

```python
panel = ml.build_panel(
    bars,                      # {symbol: DataFrame with close[, volume]}
    feature_windows=(5, 21, 63),
    label_horizon=21,
)
```

Returns a `MultiIndex(date, symbol)` DataFrame with leak-free features built from each day's
known history:

- `ret_1`
- `mom_w = close / close.shift(w) - 1`
- `vol_w` (annualized realized volatility)
- `ma_gap_21`, `ma_gap_63`
- `volume_trend` (log short/long average volume ratio when volume is present)
- `forward_return = close.shift(-label_horizon) / close - 1` (training label)
- `label_date` (date at which the label becomes known; used to prevent split leakage)

`ml.feature_columns(panel)` lists the numeric feature columns.

### Models

```python
ridge = ml.RidgeRegressor(alpha=50.0)          # closed-form standardized ridge
logistic = ml.LogisticClassifier(l2=1.0, learning_rate=0.25, epochs=220)
```

Both expose `.fit(X, y)` and `.predict(X)` (logistic also `.predict_proba(X)`).

### Cross-sectional workflow

```python
model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))

# Fit only on Train rows; labels whose label_date spills past train_end are automatically
# excluded so validation prices cannot leak into training labels.
model.fit(panel, train_start=TRAIN_START, train_end=TRAIN_END)

train_metrics = model.evaluate(panel, start=TRAIN_START, end=TRAIN_END)
val_metrics = model.evaluate(panel, start=VAL_START, end=VAL_END)
# Only after freezing the model / features / hyperparameters:
oos_metrics = model.evaluate(panel, start=OOS_START, end=OOS_END)

weights = model.weights(panel, as_of=VAL_END, top_n=10, gross=1.0)
```

`evaluate(...)` returns `n_dates`, `n_obs`, average Pearson `ic`, rank `rank_ic`, and directional
`hit_rate`. `weights(...)` converts scores into target weights:

```python
ml.weights_from_scores(
    scores, top_n=5, long_short=True, dollar_neutral=True, gross=1.0
)
```

Long-only equal-weights the top `top_n`; long/short allocates `gross/2` per leg and is
dollar-neutral when requested. The same helpers are available in Strategy Console `on_rebalance`
so a model recipe can move from notebook to a ledger-backed backtest.

## Example library

The normal Strategy Library seeds three ML examples alongside the existing examples (plus a
**Beta Core** fund tagged `layer_type="beta"`):

- **ML Ridge Cross-Sectional (Long Top-N)**
- **ML Logistic Direction Classifier**
- **ML Ridge Long/Short (Dollar-Neutral)**

New examples are appended once via `sync_example_library()` (version-marked, never overwriting
user strategies). In Research Lab, the **ML template** button creates a notebook pre-configured
with the active project's Train/Validation/OOS dates. Its data-loading cell reads only through
`VAL_END` while the project is building; a separate marked OOS cell attempts to load through
`OOS_END` and raises a permission error until the project is frozen, after which it can be run
once.

## Limitations / next ideas

- Only linear/ridge and logistic models are built in; adding tree/boosted/MLP models would
  require either a pure-NumPy implementation or a controlled dependency/sandbox design.
- Panels are built from data loaded into the run; very large universes/histories should slice
  `bars` to a bounded history window as the example strategies do.
- Model artifacts are not yet persisted separately from strategy code; saving a fitted model
  (weights + feature spec) and loading it read-only in live/OOS is a natural next step.
