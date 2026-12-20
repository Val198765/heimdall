"""Lightweight, dependency-free AI/ML research framework for Heimdall.

Designed for two environments that share the same restricted namespace:
- Research Lab notebooks (`ml` helper object)
- Strategy Console code (`ml` helper object inside `on_rebalance`)

It provides deterministic, pure NumPy/Pandas primitives for cross-sectional model training:

- `RidgeRegressor` — closed-form L2-regularized linear regression with internal standardization
- `LogisticClassifier` — standardized L2 logistic regression via full-batch gradient descent
- `build_panel(bars_by_symbol, ...)` — vectorized cross-sectional feature + forward-return panel
  indexed by (date, symbol), with features built strictly from each day's known history
- `CrossSectionalModel` — fit on a date range, score a date, convert scores into portfolio
  weights, and evaluate information coefficient / hit rate on validation/OOS windows
- `weights_from_scores` — top-N long-only or long/short (dollar-neutral) weight construction
- `default_splits` — shared train / validation / OOS date split helper

All helpers avoid lookahead by construction: features at date T use bars up to T only; the
training label is the forward return over `label_horizon` rows, and rows without a label are
ignored during fitting.  For one-time OOS evaluation use the project workflow date splits and
OOS lock in Project Home.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Mapping

import numpy as np
import pandas as pd

from app.core.date_splits import default_date_splits

_LABEL_COLUMN = "forward_return"


def _as_2d(X: Any) -> np.ndarray:
    if isinstance(X, pd.DataFrame):
        arr = X.to_numpy(dtype=float)
    else:
        arr = np.asarray(X, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    if arr.ndim != 2:
        raise ValueError("X must be a 2D matrix / DataFrame")
    return arr


def _as_1d(y: Any) -> np.ndarray:
    if isinstance(y, (pd.Series, pd.Index)):
        arr = y.to_numpy(dtype=float)
    else:
        arr = np.asarray(y, dtype=float)
    return arr.reshape(-1)


def _continuous_scores(model: Any, X: Any) -> np.ndarray:
    """Use classifier probabilities as continuous scores when available, else predictions."""
    fn = getattr(model, "predict_proba", None)
    if callable(fn):
        return np.asarray(fn(X), dtype=float).reshape(-1)
    return np.asarray(model.predict(X), dtype=float).reshape(-1)


@dataclass
class StandardScaler:
    mean_: np.ndarray | None = None
    scale_: np.ndarray | None = None

    def fit(self, X: Any) -> "StandardScaler":
        arr = _as_2d(X)
        mean = np.nanmean(arr, axis=0)
        mean = np.where(np.isfinite(mean), mean, 0.0)
        centered = arr - mean
        scale = np.nanstd(centered, axis=0)
        scale = np.where(np.isfinite(scale) & (scale > 1e-12), scale, 1.0)
        self.mean_ = mean
        self.scale_ = scale
        return self

    def transform(self, X: Any) -> np.ndarray:
        if self.mean_ is None or self.scale_ is None:
            raise RuntimeError("StandardScaler must be fitted before transform")
        arr = _as_2d(X)
        out = (arr - self.mean_) / self.scale_
        return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)

    def fit_transform(self, X: Any) -> np.ndarray:
        return self.fit(X).transform(X)


class RidgeRegressor:
    """Closed-form ridge regression, standardized internally for cross-sectional features."""

    def __init__(self, alpha: float = 10.0, fit_intercept: bool = True):
        if alpha < 0:
            raise ValueError("alpha must be >= 0")
        self.alpha = float(alpha)
        self.fit_intercept = bool(fit_intercept)
        self.scaler_: StandardScaler | None = None
        self.coef_: np.ndarray | None = None
        self.intercept_: float = 0.0

    def fit(self, X: Any, y: Any) -> "RidgeRegressor":
        Xa = _as_2d(X)
        ya = _as_1d(y)
        if len(Xa) != len(ya):
            raise ValueError("X and y must have the same number of rows")
        mask = np.isfinite(ya) & np.isfinite(Xa).all(axis=1)
        if mask.sum() < 2:
            raise ValueError("Need at least two finite observations to fit RidgeRegressor")
        Xa = Xa[mask]
        ya = ya[mask]
        self.scaler_ = StandardScaler().fit(Xa)
        Xs = self.scaler_.transform(Xa)
        y_mean = float(ya.mean()) if self.fit_intercept else 0.0
        yc = ya - y_mean
        p = Xs.shape[1]
        gram = Xs.T @ Xs + self.alpha * np.eye(p)
        rhs = Xs.T @ yc
        try:
            coef = np.linalg.solve(gram, rhs)
        except np.linalg.LinAlgError:
            coef = np.linalg.pinv(gram) @ rhs
        self.coef_ = coef
        self.intercept_ = y_mean
        return self

    def predict(self, X: Any) -> np.ndarray:
        if self.coef_ is None or self.scaler_ is None:
            raise RuntimeError("RidgeRegressor must be fitted before predict")
        Xs = self.scaler_.transform(X)
        return Xs @ self.coef_ + self.intercept_


class LogisticClassifier:
    """Standardized L2 logistic regression trained with deterministic full-batch GD."""

    def __init__(
        self,
        l2: float = 1.0,
        learning_rate: float = 0.25,
        epochs: int = 300,
        threshold: float = 0.5,
    ):
        if l2 < 0:
            raise ValueError("l2 must be >= 0")
        if learning_rate <= 0:
            raise ValueError("learning_rate must be > 0")
        if epochs < 1:
            raise ValueError("epochs must be >= 1")
        self.l2 = float(l2)
        self.learning_rate = float(learning_rate)
        self.epochs = int(epochs)
        self.threshold = float(threshold)
        self.scaler_: StandardScaler | None = None
        self.coef_: np.ndarray | None = None
        self.intercept_: float = 0.0

    @staticmethod
    def _sigmoid(z: np.ndarray) -> np.ndarray:
        z = np.clip(z, -40.0, 40.0)
        return 1.0 / (1.0 + np.exp(-z))

    def fit(self, X: Any, y: Any) -> "LogisticClassifier":
        Xa = _as_2d(X)
        ya = _as_1d(y)
        if len(Xa) != len(ya):
            raise ValueError("X and y must have the same number of rows")
        mask = np.isfinite(ya) & np.isfinite(Xa).all(axis=1)
        if mask.sum() < 2:
            raise ValueError("Need at least two finite observations to fit LogisticClassifier")
        Xa = Xa[mask]
        ya = (ya[mask] > 0.0).astype(float)
        if np.all(ya == ya[0]):
            # Degenerate single-class sample: predict the constant class probability.
            self.scaler_ = StandardScaler().fit(Xa)
            self.coef_ = np.zeros(Xa.shape[1])
            self.intercept_ = 10.0 if ya[0] > 0.5 else -10.0
            return self
        self.scaler_ = StandardScaler().fit(Xa)
        Xs = self.scaler_.transform(Xa)
        n, p = Xs.shape
        w = np.zeros(p)
        b = 0.0
        lr = self.learning_rate
        for _ in range(self.epochs):
            pred = self._sigmoid(Xs @ w + b)
            err = pred - ya
            grad_w = (Xs.T @ err) / n + (self.l2 / n) * w
            grad_b = float(err.mean())
            w -= lr * grad_w
            b -= lr * grad_b
        self.coef_ = w
        self.intercept_ = float(b)
        return self

    def predict_proba(self, X: Any) -> np.ndarray:
        if self.coef_ is None or self.scaler_ is None:
            raise RuntimeError("LogisticClassifier must be fitted before predict_proba")
        Xs = self.scaler_.transform(X)
        return self._sigmoid(Xs @ self.coef_ + self.intercept_)

    def predict(self, X: Any) -> np.ndarray:
        return (self.predict_proba(X) >= self.threshold).astype(int)


def build_panel(
    bars_by_symbol: Mapping[str, pd.DataFrame],
    *,
    feature_windows: tuple[int, ...] = (5, 21, 63),
    label_horizon: int = 21,
    include_volume: bool = True,
) -> pd.DataFrame:
    """Build a MultiIndex (date, symbol) panel of cross-sectional features + forward return.

    Features at each date use only that symbol's data up to that date (no lookahead):
    `ret_1`, momentum `mom_w = close/close.shift(w)-1`, annualized realized volatility
    `vol_w`, moving-average gaps `ma_gap_21`/`ma_gap_63`, and `volume_trend` when volume is
    available.  `forward_return` is `close.shift(-label_horizon)/close - 1`; rows near the
    end of the sample have NaN labels and are excluded from training automatically.
    """
    if label_horizon < 1:
        raise ValueError("label_horizon must be >= 1")
    windows = sorted({int(w) for w in feature_windows if int(w) >= 1})
    if not windows:
        raise ValueError("feature_windows must contain at least one positive window")
    frames: list[pd.DataFrame] = []
    for symbol, raw in bars_by_symbol.items():
        if raw is None or len(raw) == 0 or "close" not in raw.columns:
            continue
        df = raw.copy()
        idx = pd.to_datetime(df.index).normalize()
        if not idx.is_monotonic_increasing:
            order = np.argsort(idx)
            df = df.iloc[order]
            idx = idx[order]
        df.index = idx
        close = pd.to_numeric(df["close"], errors="coerce").astype(float)
        close = close.where(close > 0)
        if close.notna().sum() < 2:
            continue
        ret = close.pct_change(fill_method=None)
        data: dict[str, pd.Series] = {"ret_1": ret}
        for w in windows:
            data[f"mom_{w}"] = close / close.shift(w) - 1.0
            data[f"vol_{w}"] = ret.rolling(w, min_periods=max(2, min(w, 10))).std(ddof=0) * np.sqrt(252.0)
        data["ma_gap_21"] = close / close.rolling(21, min_periods=10).mean() - 1.0
        data["ma_gap_63"] = close / close.rolling(63, min_periods=20).mean() - 1.0
        if include_volume and "volume" in df.columns:
            vol = pd.to_numeric(df["volume"], errors="coerce").astype(float)
            vol_short = vol.rolling(5, min_periods=2).mean()
            vol_long = vol.rolling(63, min_periods=20).mean()
            ratio = vol_short / vol_long.replace(0.0, np.nan)
            data["volume_trend"] = np.log(ratio.where(ratio > 0))
        data[_LABEL_COLUMN] = close.shift(-label_horizon) / close - 1.0
        frame = pd.DataFrame(data, index=df.index)
        frame["label_date"] = pd.Series(df.index, index=df.index).shift(-label_horizon)
        frame = frame.replace([np.inf, -np.inf], np.nan)
        feature_cols = [c for c in frame.columns if c not in (_LABEL_COLUMN, "label_date")]
        frame = frame[frame[feature_cols].notna().any(axis=1)]
        if frame.empty:
            continue
        multi = pd.MultiIndex.from_arrays(
            [frame.index, [str(symbol)] * len(frame)], names=["date", "symbol"]
        )
        frame.index = multi
        frames.append(frame)
    if not frames:
        return pd.DataFrame(columns=[_LABEL_COLUMN])
    panel = pd.concat(frames).sort_index()
    panel.index = panel.index.set_names(["date", "symbol"])
    return panel


def feature_columns(panel: pd.DataFrame, label_column: str = _LABEL_COLUMN) -> list[str]:
    return [
        str(col)
        for col in panel.columns
        if col != label_column and pd.api.types.is_numeric_dtype(panel[col])
    ]


_infer_feature_columns = feature_columns


def weights_from_scores(
    scores: Mapping[str, float] | pd.Series,
    *,
    top_n: int = 10,
    long_short: bool = False,
    dollar_neutral: bool = False,
    gross: float = 1.0,
) -> dict[str, float]:
    """Convert symbol scores into normalized portfolio target weights (multiples of NAV)."""
    if isinstance(scores, pd.Series):
        s = pd.to_numeric(scores, errors="coerce").dropna()
    else:
        s = pd.Series({str(k): float(v) for k, v in scores.items() if v is not None})
        s = pd.to_numeric(s, errors="coerce").dropna()
    s = s[np.isfinite(s.to_numpy(dtype=float))]
    if s.empty or top_n < 1:
        return {}
    s = s.sort_values(ascending=False)
    gross = max(float(gross), 0.0)
    if long_short or dollar_neutral:
        if len(s) < 2:
            return {}
        n = max(1, min(int(top_n), len(s) // 2))
        longs = list(s.index[:n])
        shorts = list(s.index[-n:])
        side_gross = gross / 2.0
        out: dict[str, float] = {}
        if side_gross > 0:
            for sym in longs:
                out[str(sym)] = side_gross / n
            for sym in shorts:
                out[str(sym)] = -side_gross / n
        return out
    n = max(1, min(int(top_n), len(s)))
    if gross <= 0:
        return {}
    w = gross / n
    return {str(sym): w for sym in s.index[:n]}


def _finite_float_list(values: Any, label: str) -> list[float]:
    arr = np.asarray(values, dtype=float).reshape(-1)
    if arr.size == 0:
        raise ValueError(f"model artifact {label} cannot be empty")
    if not np.isfinite(arr).all():
        raise ValueError(f"model artifact {label} must contain only finite numbers")
    return [float(v) for v in arr.tolist()]


def _export_estimator(model: Any) -> dict[str, Any]:
    if isinstance(model, RidgeRegressor):
        kind = "ridge"
        params = {"alpha": model.alpha, "fit_intercept": model.fit_intercept}
    elif isinstance(model, LogisticClassifier):
        kind = "logistic"
        params = {
            "l2": model.l2,
            "learning_rate": model.learning_rate,
            "epochs": model.epochs,
            "threshold": model.threshold,
        }
    else:
        raise TypeError(
            "Only RidgeRegressor and LogisticClassifier can be saved as model artifacts; "
            f"got {type(model).__name__}."
        )
    if model.coef_ is None or model.scaler_ is None or model.scaler_.mean_ is None or model.scaler_.scale_ is None:
        raise RuntimeError("Model must be fitted before saving as an artifact.")
    mean = _finite_float_list(model.scaler_.mean_, "scaler mean")
    scale = _finite_float_list(model.scaler_.scale_, "scaler scale")
    coef = _finite_float_list(model.coef_, "coef")
    if not (len(mean) == len(scale) == len(coef)):
        raise RuntimeError("Fitted model has inconsistent feature dimensions.")
    intercept = float(model.intercept_)
    if not np.isfinite(intercept):
        raise RuntimeError("Fitted model intercept is not finite.")
    return {
        "model_type": kind,
        "params": params,
        "scaler": {"mean": mean, "scale": scale},
        "coef": coef,
        "intercept": intercept,
    }


def _rebuild_estimator(state: Mapping[str, Any]) -> Any:
    scaler_state = state.get("scaler")
    if not isinstance(scaler_state, Mapping):
        raise ValueError("model artifact is missing scaler statistics")
    mean = np.asarray(_finite_float_list(scaler_state.get("mean"), "scaler mean"), dtype=float)
    scale = np.asarray(_finite_float_list(scaler_state.get("scale"), "scaler scale"), dtype=float)
    coef = np.asarray(_finite_float_list(state.get("coef"), "coef"), dtype=float)
    if not (mean.shape == scale.shape == coef.shape):
        raise ValueError("model artifact feature dimensions do not match between scaler and coefficients")
    params = state.get("params") or {}
    if not isinstance(params, Mapping):
        raise ValueError("model artifact params must be a mapping")
    kind = state.get("model_type")
    if kind == "ridge":
        estimator: Any = RidgeRegressor(
            alpha=float(params.get("alpha", 10.0)),
            fit_intercept=bool(params.get("fit_intercept", True)),
        )
    elif kind == "logistic":
        estimator = LogisticClassifier(
            l2=float(params.get("l2", 1.0)),
            learning_rate=float(params.get("learning_rate", 0.25)),
            epochs=int(params.get("epochs", 300)),
            threshold=float(params.get("threshold", 0.5)),
        )
    else:
        raise ValueError(f"unsupported model_type {kind!r} in model artifact")
    estimator.scaler_ = StandardScaler(mean_=mean, scale_=scale)
    estimator.coef_ = coef
    try:
        estimator.intercept_ = float(state.get("intercept", 0.0))
    except (TypeError, ValueError) as exc:
        raise ValueError("model artifact intercept must be numeric") from exc
    if not np.isfinite(estimator.intercept_):
        raise ValueError("model artifact intercept must be finite")
    return estimator


class CrossSectionalModel:
    """Fit a model on a (date, symbol) panel, then score / weight / evaluate cross-sections.

    Models returned by `load_model(...)` are created with `read_only=True` so a saved artifact
    cannot be silently refit in OOS/live code; `.fit(...)` raises until a new model is created.
    """

    def __init__(
        self,
        model: Any | None = None,
        *,
        label_column: str = _LABEL_COLUMN,
        read_only: bool = False,
    ):
        self.model = model if model is not None else RidgeRegressor(alpha=10.0)
        self.label_column = label_column
        self.feature_columns_: list[str] | None = None
        self.read_only = bool(read_only)

    def export_state(self) -> dict[str, Any]:
        """Return a JSON-serializable artifact (feature spec + scaler + coefficients)."""
        if self.feature_columns_ is None:
            raise RuntimeError("CrossSectionalModel must be fitted before saving as an artifact.")
        return {
            "label_column": self.label_column,
            "feature_columns": list(self.feature_columns_),
            **_export_estimator(self.model),
        }

    @classmethod
    def from_state(cls, state: Mapping[str, Any], *, read_only: bool = True) -> "CrossSectionalModel":
        if not isinstance(state, Mapping):
            raise ValueError("model artifact must be a mapping")
        features = state.get("feature_columns")
        if not isinstance(features, list) or not features:
            raise ValueError("model artifact is missing feature_columns")
        feature_cols = [str(c) for c in features]
        estimator = _rebuild_estimator(state)
        if len(feature_cols) != len(estimator.coef_):
            raise ValueError("model artifact feature_columns length does not match coefficients")
        obj = cls(
            model=estimator,
            label_column=str(state.get("label_column") or _LABEL_COLUMN),
            read_only=read_only,
        )
        obj.feature_columns_ = feature_cols
        return obj

    def _ensure_panel(self, panel: pd.DataFrame) -> None:
        if not isinstance(panel, pd.DataFrame) or panel.empty:
            raise ValueError("panel must be a non-empty MultiIndex (date, symbol) DataFrame")
        if not isinstance(panel.index, pd.MultiIndex) or panel.index.nlevels < 2:
            raise ValueError("panel must have a MultiIndex of (date, symbol)")

    def fit(
        self,
        panel: pd.DataFrame,
        *,
        train_start: Any | None = None,
        train_end: Any | None = None,
        feature_columns: list[str] | None = None,
    ) -> "CrossSectionalModel":
        if self.read_only:
            raise RuntimeError(
                "Loaded ML model artifacts are read-only; create a new CrossSectionalModel to retrain."
            )
        self._ensure_panel(panel)
        if self.label_column not in panel.columns:
            raise ValueError(f"panel is missing label column {self.label_column!r}")
        cols = list(feature_columns) if feature_columns is not None else (
            self.feature_columns_ or _infer_feature_columns(panel, self.label_column)
        )
        if not cols:
            raise ValueError("panel has no numeric feature columns")
        dates = pd.to_datetime(panel.index.get_level_values(0))
        labels = pd.to_numeric(panel[self.label_column], errors="coerce")
        mask = np.isfinite(labels.to_numpy(dtype=float))
        mask = mask & (dates >= pd.Timestamp(train_start)) if train_start is not None else mask
        if train_end is not None:
            mask = mask & (dates <= pd.Timestamp(train_end))
            if "label_date" in panel.columns:
                label_dates = pd.to_datetime(panel["label_date"], errors="coerce")
                mask = mask & (label_dates.notna() & (label_dates <= pd.Timestamp(train_end))).to_numpy()
        subset = panel.loc[mask, cols + [self.label_column]].copy()
        for col in cols + [self.label_column]:
            subset[col] = pd.to_numeric(subset[col], errors="coerce")
        subset = subset.replace([np.inf, -np.inf], np.nan).dropna()
        if subset.empty:
            raise ValueError("No complete feature rows with labels inside the training range")
        X = subset[cols]
        y = subset[self.label_column]
        self.model.fit(X, y)
        self.feature_columns_ = cols
        return self

    def predict_scores(
        self,
        panel: pd.DataFrame,
        *,
        as_of: Any | None = None,
    ) -> pd.Series:
        """Cross-sectional scores for the latest date <= as_of (or latest panel date)."""
        self._ensure_panel(panel)
        if self.feature_columns_ is None:
            raise RuntimeError("CrossSectionalModel must be fitted first")
        cols = self.feature_columns_
        dates = pd.to_datetime(panel.index.get_level_values(0))
        if as_of is not None:
            dates = dates[dates <= pd.Timestamp(as_of)]
        if len(dates) == 0:
            return pd.Series(dtype=float)
        latest = dates.max()
        day_rows = panel.loc[panel.index.get_level_values(0) == latest]
        if day_rows.empty:
            return pd.Series(dtype=float)
        X = day_rows[cols].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        if X.empty:
            return pd.Series(dtype=float)
        preds = _continuous_scores(self.model, X)
        symbols = [str(sym) for sym in X.index.get_level_values(1)]
        series = pd.Series(preds, index=symbols, name="score")
        return series.groupby(level=0).mean()

    def weights(
        self,
        panel: pd.DataFrame,
        *,
        as_of: Any | None = None,
        top_n: int = 10,
        long_short: bool = False,
        dollar_neutral: bool = False,
        gross: float = 1.0,
    ) -> dict[str, float]:
        scores = self.predict_scores(panel, as_of=as_of)
        if scores.empty:
            return {}
        return weights_from_scores(
            scores,
            top_n=top_n,
            long_short=long_short,
            dollar_neutral=dollar_neutral,
            gross=gross,
        )

    def evaluate(
        self,
        panel: pd.DataFrame,
        *,
        start: Any | None = None,
        end: Any | None = None,
    ) -> dict[str, Any]:
        """Average cross-sectional IC (Pearson/Spearman) and directional hit rate on a window."""
        self._ensure_panel(panel)
        if self.label_column not in panel.columns:
            raise ValueError(f"panel is missing label column {self.label_column!r}")
        if self.feature_columns_ is None:
            raise RuntimeError("CrossSectionalModel must be fitted first")
        cols = self.feature_columns_
        dates = pd.to_datetime(panel.index.get_level_values(0))
        mask = panel[self.label_column].notna()
        if start is not None:
            mask &= dates >= pd.Timestamp(start)
        if end is not None:
            mask &= dates <= pd.Timestamp(end)
            if "label_date" in panel.columns:
                label_dates = pd.to_datetime(panel["label_date"], errors="coerce")
                mask &= (label_dates.notna() & (label_dates <= pd.Timestamp(end))).to_numpy()
        subset = panel.loc[np.asarray(mask)]
        if subset.empty:
            return {"n_dates": 0, "n_obs": 0, "ic": None, "rank_ic": None, "hit_rate": None}
        ics: list[float] = []
        rank_ics: list[float] = []
        hits: list[float] = []
        observations = 0
        for dt in pd.Index(pd.to_datetime(subset.index.get_level_values(0))).unique():
            day = subset.loc[subset.index.get_level_values(0) == dt]
            work = day[cols + [self.label_column]].copy()
            for col in cols + [self.label_column]:
                work[col] = pd.to_numeric(work[col], errors="coerce")
            work = work.replace([np.inf, -np.inf], np.nan).dropna()
            if len(work) < 3:
                continue
            X = work[cols]
            preds = pd.Series(_continuous_scores(self.model, X), index=X.index)
            labels = work[self.label_column]
            if len(labels) < 3 or labels.nunique() < 2 or preds.nunique() < 2:
                continue
            observations += len(labels)
            ics.append(float(preds.corr(labels)))
            rank_ics.append(float(preds.rank().corr(labels.rank())))
            hits.append(float((np.sign(preds.to_numpy()) == np.sign(labels.to_numpy())).mean()))
        def mean(vals: list[float]) -> float | None:
            clean = [v for v in vals if np.isfinite(v)]
            return float(np.mean(clean)) if clean else None
        return {
            "n_dates": len(ics),
            "n_obs": observations,
            "ic": mean(ics),
            "rank_ic": mean(rank_ics),
            "hit_rate": mean(hits),
        }


def save_model(
    name: str,
    model: CrossSectionalModel,
    *,
    description: str = "",
    metrics: Mapping[str, Any] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Persist a fitted CrossSectionalModel as a named JSON model artifact.

    Returns a compact summary (id, name, model_type, feature_columns, metrics, timestamps).
    The saved artifact contains only the feature spec, scaler statistics, coefficients and
    hyperparameters — no pickle / executable code. Use `load_model(name_or_id)` to load it
    read-only in later notebooks, Strategy Console, OOS or live code.
    """
    if not isinstance(model, CrossSectionalModel):
        raise TypeError("save_model expects a CrossSectionalModel instance")
    state = model.export_state()
    from app.core.ml_model_store import save_ml_model

    record = save_ml_model(
        name,
        state,
        description=description,
        metrics=dict(metrics or {}),
        overwrite=overwrite,
    )
    return record.summary()


def load_model(identifier: str) -> CrossSectionalModel:
    """Load a saved model artifact by id or name as a read-only CrossSectionalModel."""
    from app.core.ml_model_store import get_ml_model

    record = get_ml_model(identifier)
    if record is None:
        raise KeyError(f"ML model artifact {identifier!r} was not found")
    return CrossSectionalModel.from_state(record.artifact, read_only=True)


def list_models() -> list[dict[str, Any]]:
    """List saved ML model artifact summaries (no raw coefficient arrays)."""
    from app.core.ml_model_store import list_ml_models

    return [record.summary() for record in list_ml_models()]


_ML_CORE_API = {
    "RidgeRegressor": RidgeRegressor,
    "LogisticClassifier": LogisticClassifier,
    "StandardScaler": StandardScaler,
    "CrossSectionalModel": CrossSectionalModel,
    "build_panel": build_panel,
    "feature_columns": feature_columns,
    "weights_from_scores": weights_from_scores,
    "default_splits": default_date_splits,
}

# Research Lab notebooks can train/save/load/list artifacts.
SAFE_ML_API = SimpleNamespace(
    **_ML_CORE_API,
    save_model=save_model,
    load_model=load_model,
    list_models=list_models,
)

# Strategy Console / OOS / live code can only load saved artifacts read-only (no save side
# effects during backtests/rebalances).
STRATEGY_ML_API = SimpleNamespace(
    **_ML_CORE_API,
    load_model=load_model,
    list_models=list_models,
)
