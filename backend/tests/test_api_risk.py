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
