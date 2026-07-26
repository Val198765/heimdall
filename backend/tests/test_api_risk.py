from fastapi.testclient import TestClient

from tests.conftest import EQUAL_WEIGHT_CODE


def _sleeves():
    return [
        {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "min_weight": 0.0, "max_weight": 1.0},
        {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "min_weight": 0.0, "max_weight": 1.0},
    ]


def test_optimize_mean_variance_mode(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "mean_variance"
    assert set(body["weights"].keys()) == {"sleeve-a", "sleeve-b"}
    assert body["sleeve_fundamental_law"].keys() == {"sleeve-a", "sleeve-b"}


def test_optimize_risk_budgeted_mode(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "target_tracking_error": 0.05,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "risk_budgeted"
    assert body["ex_ante_tracking_error_annualized"] is not None


def test_optimize_requires_at_least_one_sleeve(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={"sleeves": [], "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-02-15"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "at least one sleeve" in body["error"]


def test_optimize_returns_stress_tests(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    names = {s["scenario"] for s in body["stress_tests"]}
    assert names == {"Rate +100bp", "Equity -20%", "Equity -30%", "Vol spike to 40%"}
    for s in body["stress_tests"]:
        assert isinstance(s["projected_loss_pct"], float)


def test_optimize_black_litterman_mode(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "sleeve_views": {"sleeve-a": 0.10},
            "view_confidence": {"sleeve-a": 0.9},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["return_model"] == "black_litterman"


def test_optimize_resampling(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "run_resampling": True,
            "n_resamples": 25,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert {w["sleeve"] for w in body["resampled_weights"]} == {"sleeve-a", "sleeve-b"}
    for w in body["resampled_weights"]:
        assert w["resampled_std"] >= 0
