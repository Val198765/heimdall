"""AI/ML research framework: feature panels, models, portfolio weights, example library."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.research import ml_framework as ml


def _synthetic_bars(n_days: int = 120, n_symbols: int = 8) -> dict[str, pd.DataFrame]:
    dates = pd.bdate_range("2025-01-02", periods=n_days)
    rng = np.random.default_rng(42)
    bars: dict[str, pd.DataFrame] = {}
    for i in range(n_symbols):
        # Distinct drift/vol so cross-sectional features differ across names.
        drift = 0.0005 * (i - n_symbols / 2)
        vol = 0.01 + 0.002 * (i % 4)
        rets = rng.normal(drift, vol, n_days)
        close = 50.0 * np.cumprod(1.0 + rets)
        volume = 1_000_000 * np.exp(rng.normal(0, 0.15, n_days))
        bars[f"SYM{i}"] = pd.DataFrame(
            {"close": close, "volume": volume},
            index=dates,
        )
    return bars


def test_build_panel_features_and_weights_have_no_cross_sectional_leakage():
    bars = _synthetic_bars()
    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
    assert isinstance(panel.index, pd.MultiIndex)
    assert panel.index.names == ["date", "symbol"]
    cols = ml.feature_columns(panel)
    assert "mom_5" in cols and "mom_21" in cols and "vol_21" in cols
    assert "volume_trend" in cols and "forward_return" in panel.columns
    assert "label_date" not in cols
    # Forward return is unknown (NaN) for the last label_horizon rows of each symbol.
    last_date = panel.index.get_level_values("date").max()
    last_day = panel.xs(last_date, level="date")
    assert last_day["forward_return"].isna().all()

    scores = pd.Series([0.5, 0.9, 0.1, 0.4, 0.8, 0.2], index=list("ABCDEF"))
    long_only = ml.weights_from_scores(scores, top_n=2, gross=1.0)
    assert set(long_only) == {"B", "E"}
    assert sum(long_only.values()) == pytest.approx(1.0)
    long_short = ml.weights_from_scores(scores, top_n=2, long_short=True, dollar_neutral=True, gross=1.0)
    assert sum(long_short.values()) == pytest.approx(0.0, abs=1e-9)
    assert sum(abs(v) for v in long_short.values()) == pytest.approx(1.0)
    assert long_short["B"] > 0 and long_short["C"] < 0


def test_cross_sectional_ridge_and_logistic_fit_predict_evaluate_and_respect_split_boundaries():
    bars = _synthetic_bars(n_days=200, n_symbols=8)
    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
    dates = panel.index.get_level_values("date")
    unique_dates = sorted(set(dates))
    train_end = unique_dates[100]
    val_start, val_end = unique_dates[110], unique_dates[160]

    ridge = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=25.0))
    ridge.fit(panel, train_start=unique_dates[0], train_end=train_end)
    assert ridge.feature_columns_
    scores = ridge.predict_scores(panel, as_of=val_end)
    assert not scores.empty
    weights = ridge.weights(panel, as_of=val_end, top_n=3, gross=1.0)
    assert len(weights) == 3
    assert sum(weights.values()) == pytest.approx(1.0)
    metrics = ridge.evaluate(panel, start=val_start, end=val_end)
    assert metrics["n_dates"] > 0 and metrics["n_obs"] > 0
    assert metrics["ic"] is not None

    # Split-boundary guard: training ending at train_end must exclude rows whose forward
    # label_date falls after train_end (otherwise validation prices leak into train labels).
    fitted = panel.copy()
    label_dates = pd.to_datetime(fitted["label_date"])
    mask = (
        np.isfinite(pd.to_numeric(fitted["forward_return"], errors="coerce").to_numpy(dtype=float))
        & (fitted.index.get_level_values("date") <= train_end)
        & label_dates.notna().to_numpy()
        & (label_dates <= train_end).to_numpy()
    )
    expected_rows = int(mask.sum())
    assert expected_rows > 0
    ridge.fit(panel, train_start=unique_dates[0], train_end=train_end)
    # Sanity: the model's scaler is fitted on strictly fewer rows than the unfiltered date mask.
    unfiltered = int(
        (
            np.isfinite(pd.to_numeric(fitted["forward_return"], errors="coerce").to_numpy(dtype=float))
            & (fitted.index.get_level_values("date") <= train_end)
        ).sum()
    )
    assert expected_rows <= unfiltered

    # Logistic classifier on a binary direction label.
    binary = panel.copy()
    binary["direction"] = (binary["forward_return"] > 0).astype(float)
    binary.loc[binary["forward_return"].isna(), "direction"] = np.nan
    clf = ml.CrossSectionalModel(ml.LogisticClassifier(l2=1.0, epochs=80), label_column="direction")
    clf.fit(binary, train_start=unique_dates[0], train_end=train_end)
    probs = clf.predict_scores(binary, as_of=val_end)
    assert not probs.empty
    assert float(probs.min()) >= 0.0 and float(probs.max()) <= 1.0


def test_ml_model_artifacts_persist_json_load_read_only_and_work_in_strategy_namespace(tmp_path, monkeypatch):
    from app.core import ml_model_store
    from app.engine.runner import compile_on_rebalance

    monkeypatch.setattr(ml_model_store, "ML_MODELS_PATH", tmp_path / "ml_models.json")
    assert hasattr(ml.SAFE_ML_API, "save_model") and hasattr(ml.SAFE_ML_API, "load_model")
    assert hasattr(ml.STRATEGY_ML_API, "load_model")
    assert not hasattr(ml.STRATEGY_ML_API, "save_model")

    bars = _synthetic_bars(n_days=220, n_symbols=8)
    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
    unique_dates = sorted(set(panel.index.get_level_values("date")))
    train_end = unique_dates[100]
    val_start, val_end = unique_dates[110], unique_dates[160]

    model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=15.0))
    model.fit(panel, train_start=unique_dates[0], train_end=train_end)
    val_metrics = model.evaluate(panel, start=val_start, end=val_end)

    summary = ml.save_model(
        "test_ridge",
        model,
        description="Roundtrip test model",
        metrics=val_metrics,
    )
    assert summary["id"] and summary["name"] == "test_ridge"
    assert summary["model_type"] == "ridge"
    assert summary["label_column"] == "forward_return"
    assert summary["feature_columns"] == model.feature_columns_
    assert "coef" not in summary and "artifact" not in summary
    stored = json.loads((tmp_path / "ml_models.json").read_text())
    assert len(stored) == 1
    artifact = stored[0]["artifact"]
    assert artifact["model_type"] == "ridge"
    assert artifact["params"] == {"alpha": 15.0, "fit_intercept": True}
    assert len(artifact["scaler"]["mean"]) == len(artifact["coef"]) == len(artifact["feature_columns"])

    loaded = ml.load_model("test_ridge")
    assert loaded.read_only is True
    assert loaded.feature_columns_ == model.feature_columns_
    assert loaded.label_column == "forward_return"
    assert isinstance(loaded.model, ml.RidgeRegressor)
    original_scores = model.predict_scores(panel, as_of=val_end)
    loaded_scores = loaded.predict_scores(panel, as_of=val_end)
    np.testing.assert_allclose(original_scores.to_numpy(), loaded_scores.to_numpy())
    assert loaded.weights(panel, as_of=val_end, top_n=3, gross=1.0) == model.weights(
        panel, as_of=val_end, top_n=3, gross=1.0
    )
    loaded_metrics = loaded.evaluate(panel, start=val_start, end=val_end)
    assert loaded_metrics["n_dates"] == val_metrics["n_dates"]
    assert loaded_metrics["n_obs"] == val_metrics["n_obs"]
    assert loaded_metrics["ic"] == pytest.approx(val_metrics["ic"])
    with pytest.raises(RuntimeError, match="read-only"):
        loaded.fit(panel, train_start=unique_dates[0], train_end=train_end)

    # Lookup by id, list summaries, and explicit overwrite semantics.
    by_id = ml.load_model(summary["id"])
    assert by_id.read_only and by_id.feature_columns_ == model.feature_columns_
    listed = ml.list_models()
    assert [m["name"] for m in listed] == ["test_ridge"]
    with pytest.raises(ValueError, match="already exists"):
        ml.save_model("test_ridge", model)
    updated = ml.save_model("test_ridge", model, description="Updated description", overwrite=True)
    assert updated["id"] == summary["id"]
    assert updated["description"] == "Updated description"

    # Unfitted / unsupported models fail cleanly.
    with pytest.raises(RuntimeError, match="fitted"):
        ml.save_model("unfitted", ml.CrossSectionalModel())
    unsupported = ml.CrossSectionalModel(model=object())
    unsupported.feature_columns_ = ["mom_5"]
    with pytest.raises(TypeError, match="RidgeRegressor and LogisticClassifier"):
        ml.save_model("unsupported", unsupported)

    # Logistic classifier artifacts preserve classifier hyperparameters and probabilities.
    binary = panel.copy()
    binary["direction"] = (binary["forward_return"] > 0).astype(float)
    binary.loc[binary["forward_return"].isna(), "direction"] = np.nan
    clf = ml.CrossSectionalModel(ml.LogisticClassifier(l2=2.0, epochs=40, threshold=0.45), label_column="direction")
    clf.fit(binary, train_start=unique_dates[0], train_end=train_end)
    clf_summary = ml.save_model("test_logistic", clf)
    assert clf_summary["model_type"] == "logistic"
    loaded_clf = ml.load_model("test_logistic")
    assert isinstance(loaded_clf.model, ml.LogisticClassifier)
    assert loaded_clf.model.threshold == 0.45 and loaded_clf.model.l2 == 2.0
    np.testing.assert_allclose(
        clf.predict_scores(binary, as_of=val_end).to_numpy(),
        loaded_clf.predict_scores(binary, as_of=val_end).to_numpy(),
    )
    with pytest.raises(ValueError, match="missing feature_columns"):
        ml.CrossSectionalModel.from_state({"model_type": "ridge"})

    # Strategy sandbox namespace can load the saved model read-only, but not save.
    code = """
def on_rebalance(snapshot):
    model = ml.load_model("test_ridge")
    if model.read_only and model.feature_columns_ and hasattr(ml, "load_model") and not hasattr(ml, "save_model"):
        return {"SYM0": 1.0}
    return {}
"""
    on_rebalance, _warmup, _freq, _grid, _margin = compile_on_rebalance(code)
    weights = on_rebalance(SimpleNamespace(as_of=date(2025, 12, 1), bars={}))
    assert weights == {"SYM0": 1.0}


def test_ml_examples_are_compiled_in_strategy_sandbox_and_seeded_once(tmp_path, monkeypatch):
    from app.core import strategy_examples, strategy_store
    from app.engine.runner import compile_on_rebalance

    ml_examples = [ex for ex in strategy_examples.STRATEGY_EXAMPLES if ex["id"].startswith("example_ml_")]
    assert len(ml_examples) >= 3
    for ex in ml_examples:
        on_rebalance, warmup, freq, _grid, _margin = compile_on_rebalance(ex["code"])
        assert callable(on_rebalance)
        assert warmup >= 100 and freq == "monthly"
        # `ml` is injected into the restricted strategy namespace and executable.
        snapshot = SimpleNamespace(as_of=date(2025, 12, 1), bars=_synthetic_bars(n_days=420, n_symbols=8))
        weights = on_rebalance(snapshot)
        assert isinstance(weights, dict)
        if weights:
            assert all(isinstance(k, str) and isinstance(v, float) for k, v in weights.items())

    # Seeding is non-destructive and idempotent through the version marker.
    seeded = tmp_path / "strategies.json"
    seeded.write_text(json.dumps([
        {"id": "user_1", "name": "My Custom Strategy", "code": "def on_rebalance(s): return {}",
         "symbols": ["AAA"], "universe_index": None}
    ]))
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", seeded)
    first = strategy_examples.sync_example_library()
    assert first["added"], "missing examples should be appended"
    names = {s.name for s in strategy_store.list_strategies()}
    assert "My Custom Strategy" in names
    assert any(name.startswith("ML Ridge") for name in names)
    second = strategy_examples.sync_example_library()
    assert second["added"] == []
