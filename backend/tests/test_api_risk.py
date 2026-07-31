import pytest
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
    assert body["mode"] == "risk_aversion"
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
            "optimize_mode": "risk_budget",
            "target_tracking_error": 0.05,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "risk_budget"
    assert body["ex_ante_tracking_error_annualized"] is not None


def test_optimize_volatility_target_mode(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "volatility_target",
            "target_volatility": 0.05,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "volatility_target"
    assert body["volatility_annualized"] <= 0.05 + 1e-6


def test_optimize_min_variance_mode(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "min_variance",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "min_variance"
    assert sum(body["weights"].values()) == pytest.approx(1.0, abs=1e-6)


def test_optimize_custom_weighting_script(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "custom",
            "weighting_code": (
                "def compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage):\n"
                "    names = list(mu.index)\n"
                "    w = max_gross_leverage / len(names)\n"
                "    return {name: w for name in names}\n"
            ),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "custom"
    assert body["weights"] == {"sleeve-a": 0.5, "sleeve-b": 0.5}


def test_optimize_custom_weighting_script_missing_code(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "custom",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "weighting_code" in body["error"]


def test_optimize_custom_weighting_script_error_surfaces(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "custom",
            "weighting_code": "def compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage):\n    raise ValueError('boom')\n",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "boom" in body["error"]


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


def test_optimize_treynor_black_mode(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "treynor_black",
            "target_tracking_error": 0.05,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "treynor_black"
    assert set(body["weights"].keys()) == {"sleeve-a", "sleeve-b"}
    assert {d["sleeve"] for d in body["treynor_black"]} == {"sleeve-a", "sleeve-b"}
    assert body["treynor_black_core_weight"] is not None


def test_optimize_treynor_black_excludes_beta_sleeve_from_active_solve(client: TestClient):
    """A sleeve tagged "beta" holding the benchmark itself has ~zero factor-adjusted alpha
    against that same benchmark -- without excluding it from the active-alpha solve, the
    optimizer has no gradient signal for that sleeve's weight and just echoes back its bounds
    midpoint starting guess, completely independent of `target_tracking_error` (the bug this
    test guards against). It should instead be excluded from the active solve and get its
    weight from the beta-neutralizing core allocation."""
    sleeves = [
        {"name": "BETA", "code": EQUAL_WEIGHT_CODE, "symbols": ["SPY"], "min_weight": 0.0, "max_weight": 1.0, "layer_type": "beta"},
        {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "min_weight": 0.0, "max_weight": 1.0, "layer_type": "alpha"},
    ]

    def run(target_te: float):
        resp = client.post(
            "/api/risk/optimize",
            json={
                "sleeves": sleeves,
                "benchmark_symbol": "SPY",
                "start": "2024-01-01",
                "end": "2024-02-15",
                "optimize_mode": "treynor_black",
                "target_tracking_error": target_te,
            },
        )
        assert resp.status_code == 200
        return resp.json()

    # FakeFeed's price series are deterministic (no noise), so both sleeves can end up with
    # ~zero residual variance and saturate their bounds at any tracking-error budget -- that
    # part of the bug (TE-insensitivity for a *real* active sleeve) is covered by a synthetic-
    # data unit test in test_weighting.py instead, where the noise is controlled. This test
    # guards the specific, always-true-regardless-of-data property: a beta sleeve's weight must
    # come from the core allocation, not the active solve.
    for body in (run(0.001), run(0.50)):
        assert body["ok"] is True
        assert body["weights"]["BETA"] == pytest.approx(body["treynor_black_core_weight"], abs=1e-9)


def test_optimize_treynor_black_rejects_more_than_one_beta_sleeve(client: TestClient):
    sleeves = [
        {"name": "BETA-1", "code": EQUAL_WEIGHT_CODE, "symbols": ["SPY"], "min_weight": 0.0, "max_weight": 1.0, "layer_type": "beta"},
        {"name": "BETA-2", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA"], "min_weight": 0.0, "max_weight": 1.0, "layer_type": "beta"},
    ]
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": sleeves,
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "treynor_black",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "at most one beta" in body["error"].lower()


def test_optimize_treynor_black_mode_custom_factor_proxies(client: TestClient):
    resp = client.post(
        "/api/risk/optimize",
        json={
            "sleeves": _sleeves(),
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "optimize_mode": "treynor_black",
            "factor_proxies": {"AAA": "Trend"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["mode"] == "treynor_black"


def test_optimize_report_pdf_returns_pdf_bytes(client: TestClient):
    resp = client.post(
        "/api/risk/optimize/report/pdf",
        json={"sleeves": _sleeves(), "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-02-15"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content[:5] == b"%PDF-"


def test_optimize_report_excel_returns_expected_sheets(client: TestClient):
    resp = client.post(
        "/api/risk/optimize/report/excel",
        json={"sleeves": _sleeves(), "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-02-15"},
    )
    assert resp.status_code == 200
    import io

    import pandas as pd

    sheets = pd.read_excel(io.BytesIO(resp.content), sheet_name=None)
    assert "Run_Parameters" in sheets
    assert "ExPost_Analytics" in sheets


def test_optimize_report_pdf_returns_400_when_no_sleeves(client: TestClient):
    resp = client.post(
        "/api/risk/optimize/report/pdf",
        json={"sleeves": [], "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-02-15"},
    )
    assert resp.status_code == 400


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
