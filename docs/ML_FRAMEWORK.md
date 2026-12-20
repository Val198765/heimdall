# AI / ML Research Framework

Heimdall has a lightweight, dependency-free (NumPy/Pandas) research framework for training
cross-sectional models and turning their predictions into portfolio sleeves. It is available in
two places that share the same definitions:

- **Research Lab notebook**: `ml` helper object alongside `pd`, `np`, `data`, `plot`
- **Strategy Console code**: `ml` helper object inside the restricted `on_rebalance` namespace

The framework is deliberately transparent and local: no external model server, no pickle
artifacts, no hidden state. All training happens in-process on data loaded for the run.
Fitted models can be saved as plain-JSON artifacts (feature spec, scaler statistics,
coefficients and hyperparameters) and loaded read-only in later notebooks, Strategy Console,
OOS and live code.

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

## Saving and loading model artifacts

A fitted `CrossSectionalModel` (wrapping `RidgeRegressor` or `LogisticClassifier`) can be
persisted by name from Research Lab notebooks:

```python
summary = ml.save_model(
    "tsx_momentum_ridge",
    model,
    description="Ridge on 5/21/63 momentum + volatility, trained through Train window",
    metrics=val_metrics,
)
summary["id"], summary["feature_columns"]
```

`ml.save_model` writes a plain-JSON artifact to `backend/data/ml_models.json` (app-owned
metadata only, Docker `/app/data` volume) containing the label column, ordered feature columns,
scaler mean/scale, coefficients, intercept and estimator hyperparameters — **no pickle or
executable code**. It returns a compact summary (id, name, model type, feature spec, metrics,
timestamps). Saving again under the same name raises `ValueError` unless `overwrite=True`.

Load it by name or id anywhere `ml` is available:

```python
loaded = ml.load_model("tsx_momentum_ridge")   # read-only CrossSectionalModel
scores = loaded.predict_scores(panel, as_of=VAL_END)
weights = loaded.weights(panel, as_of=VAL_END, top_n=10, gross=1.0)
metrics = loaded.evaluate(panel, start=VAL_START, end=VAL_END)
```

Loaded models are **read-only**: `.fit(...)` raises `RuntimeError` so a saved artifact cannot be
silently retrained in OOS/live code; create a new `CrossSectionalModel` to retrain. In Strategy
Console `on_rebalance` code, `ml.load_model` and `ml.list_models` are available (the strategy
sandbox deliberately omits `ml.save_model` so backtests/live rebalances never mutate the model
library). The artifact JSON and metadata are also available read-only through
`GET /api/ml-models` (summaries), `GET /api/ml-models/{id_or_name}` (full state) and MCP
`list_ml_models` / `get_ml_model`; `DELETE /api/ml-models/{id_or_name}` removes an artifact.

Typical OOS/live strategy pattern:

```python
MODEL_NAME = "tsx_momentum_ridge"

def on_rebalance(snapshot):
    # Load bars up to snapshot.as_of, build a panel with the same feature windows, then:
    model = ml.load_model(MODEL_NAME)          # frozen feature spec + coefficients
    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
    return model.weights(panel, as_of=snapshot.as_of, top_n=10, gross=1.0)
```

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
- Persisted artifacts support `RidgeRegressor` and `LogisticClassifier` inside
  `CrossSectionalModel`; new model families will need matching JSON export/import support.
- `ml.save_model` is available in Research Lab notebooks (the strategy sandbox exposes only
  read-only `load_model` / `list_models`). Artifacts are global library entries by name/id and
  can be overwritten explicitly with `overwrite=True`; `DELETE /api/ml-models/{id_or_name}`
  removes one.
