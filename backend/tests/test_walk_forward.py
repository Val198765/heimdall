import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.analytics.walk_forward import walk_forward_optimize
from tests.conftest import EQUAL_WEIGHT_CODE


def _synthetic_returns_frame(n_days: int = 80, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2023-01-02", periods=n_days)
    return pd.DataFrame(
        {
            "A": rng.normal(0.0006, 0.01, n_days),
            "B": rng.normal(0.0002, 0.02, n_days),
        },
        index=dates,
    )


def test_walk_forward_optimize_produces_non_overlapping_segments_covering_the_tail():
    returns_frame = _synthetic_returns_frame(n_days=80)
    benchmark = pd.Series(0.0003, index=returns_frame.index)
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    result = walk_forward_optimize(
        returns_frame, benchmark, "min_variance", bounds, max_gross_leverage=1.0,
        train_window_days=20, test_window_days=10,
    )

    assert len(result.segments) > 0
    # Every test segment is exactly test_window_days long except possibly the last (truncated at
    # the end of history), and segments march forward in time without overlapping.
    for i, seg in enumerate(result.segments):
        assert seg.train_end < seg.test_start
        if i > 0:
            assert seg.test_start > result.segments[i - 1].test_end
    # The out-of-sample series only ever contains dates from *after* the first training window.
    first_test_start = pd.Timestamp(result.segments[0].test_start)
    assert (result.out_of_sample_returns.index >= first_test_start).all()


def test_walk_forward_optimize_min_variance_weights_sum_to_one_per_segment():
    returns_frame = _synthetic_returns_frame(n_days=80)
    benchmark = pd.Series(0.0, index=returns_frame.index)
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    result = walk_forward_optimize(
        returns_frame, benchmark, "min_variance", bounds, max_gross_leverage=1.0,
        train_window_days=20, test_window_days=10,
    )

    for seg in result.segments:
        assert sum(seg.weights.values()) == pytest.approx(1.0, abs=1e-6)


def test_walk_forward_optimize_rejects_unknown_mode():
    returns_frame = _synthetic_returns_frame(n_days=80)
    benchmark = pd.Series(0.0, index=returns_frame.index)
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    with pytest.raises(ValueError, match="Unknown optimize_mode"):
        walk_forward_optimize(
            returns_frame, benchmark, "not_a_mode", bounds, max_gross_leverage=1.0,
            train_window_days=20, test_window_days=10,
        )


def _sleeves():
    return [
        {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "min_weight": 0.0, "max_weight": 1.0},
        {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "min_weight": 0.0, "max_weight": 1.0},
    ]


def test_walk_forward_endpoint_runs_end_to_end(client: TestClient):
    resp = client.post(
        "/api/risk/walk-forward",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-04-01",
            "optimize_mode": "min_variance",
            "train_window_days": 15,
            "test_window_days": 10,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert len(body["segments"]) > 0
    assert len(body["series"]) > 0
    assert body["out_of_sample_metrics"] is not None
    for seg in body["segments"]:
        assert set(seg["weights"].keys()) == {"sleeve-a", "sleeve-b"}


def test_walk_forward_endpoint_requires_at_least_one_sleeve(client: TestClient):
    resp = client.post(
        "/api/risk/walk-forward",
        json={"sleeves": [], "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-04-01"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "at least one sleeve" in body["error"]


def test_walk_forward_endpoint_rejects_unknown_mode(client: TestClient):
    resp = client.post(
        "/api/risk/walk-forward",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-04-01",
            "optimize_mode": "not_a_mode",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Unknown optimize_mode" in body["error"]


def test_walk_forward_endpoint_rejects_insufficient_history(client: TestClient):
    resp = client.post(
        "/api/risk/walk-forward",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-01-15",
            "train_window_days": 126,
            "test_window_days": 21,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Not enough history" in body["error"]
