import pytest
from fastapi.testclient import TestClient

from tests.conftest import EQUAL_WEIGHT_CODE


def test_portfolio_backtest_blends_sleeves(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.6},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.4},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["capital_allocation_leverage"] == 1.0
    assert set(body["sleeve_series"].keys()) == {"sleeve-a", "sleeve-b"}
    assert len(body["series"]) > 0
    assert body["gross_metrics"] is not None
    assert body["exposure_scaled_net_metrics"] is not None
    assert "active_return_annualized" in body["exposure_scaled_net_metrics"]


def test_portfolio_backtest_reg_t_mode_does_not_error(client: TestClient):
    """Regression test: `blend_sleeve_margin_ledgers`'s `ledger_columns` list previously omitted
    "nav", which `build_margin_ledger_series` unconditionally reads -- any reg_t-mode sleeve
    blend raised a KeyError before this fix, uncaught because no existing test combined
    margin_mode="reg_t" with the portfolio-blend endpoint."""
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "cost_model": {"margin_mode": "reg_t"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert len(body["margin_ledger_series"]) > 0
    assert body["margin_ledger_series"][0]["nav"] > 0


def test_portfolio_backtest_aggregates_tax_summary_across_sleeves(client: TestClient):
    """Regression test for the tax-lot plumbing gap: the sleeve-blend endpoint never wired
    whole_shares/tax_model through, so a fund-level Tax Summary was always silently absent."""
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.6},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.4},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "whole_shares": True,
            "tax_model": {"enabled": True},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["tax_summary"] is not None
    assert "realized_short_term_gain" in body["tax_summary"]
    assert isinstance(body["realized_gains"], list)


def test_portfolio_backtest_no_tax_summary_when_tax_model_omitted(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["tax_summary"] is None
    assert body["realized_gains"] == []


def test_portfolio_backtest_uncapped_by_default_even_above_1x_gross(client: TestClient):
    # Two sleeves at full weight each (gross 2.0) with no max_gross_leverage/min_cash_pct set --
    # must reproduce today's uncapped behavior exactly (no silent scaling).
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["capital_allocation_leverage"] == pytest.approx(2.0)


def test_portfolio_backtest_max_gross_leverage_scales_down_sleeve_weights(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "max_gross_leverage": 1.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["capital_allocation_leverage"] == pytest.approx(1.0)


def test_portfolio_backtest_min_cash_pct_reserves_cash(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.6},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.4},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "min_cash_pct": 0.2,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["capital_allocation_leverage"] == pytest.approx(0.8)


SHORT_ONLY_CODE = """
def on_rebalance(snapshot):
    return {"AAA": -0.5, "BBB": -0.5}
"""


def test_portfolio_backtest_per_security_short_borrow_override_increases_cost(client: TestClient):
    def run(overrides):
        return client.post(
            "/api/portfolio/backtest",
            json={
                "sleeves": [
                    {"name": "sleeve-a", "code": SHORT_ONLY_CODE, "symbols": ["AAA", "BBB"], "weight": 1.0},
                ],
                "benchmark_symbol": "SPY",
                "start": "2024-01-01",
                "end": "2024-02-15",
                "cost_model": {"short_borrow_bps_overrides": overrides},
            },
        ).json()

    flat = run({})
    hard_to_borrow = run({"AAA": 500.0})
    assert flat["ok"] is True
    assert hard_to_borrow["ok"] is True
    assert (
        hard_to_borrow["cost_totals"]["total_short_borrow"]
        > flat["cost_totals"]["total_short_borrow"] * 2
    )


def test_portfolio_backtest_report_pdf_returns_pdf_bytes(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest/report/pdf",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.6},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.4},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content[:5] == b"%PDF-"


def test_portfolio_backtest_report_excel_returns_expected_sheets(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest/report/excel",
        json={
            "sleeves": [
                {"name": "sleeve-a", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.6},
                {"name": "sleeve-b", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"], "weight": 0.4},
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    import io

    import pandas as pd

    sheets = pd.read_excel(io.BytesIO(resp.content), sheet_name=None)
    assert "Run_Parameters" in sheets
    assert "ExPost_Analytics" in sheets
    assert "Historical_Asset_Weights" in sheets


def test_portfolio_backtest_report_pdf_returns_400_when_no_sleeves(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest/report/pdf",
        json={"sleeves": [], "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-02-15"},
    )
    assert resp.status_code == 400


def test_portfolio_backtest_requires_at_least_one_sleeve(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest",
        json={"sleeves": [], "benchmark_symbol": "SPY", "start": "2024-01-01", "end": "2024-02-15"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "at least one sleeve" in body["error"]


def test_portfolio_backtest_sleeve_requires_exactly_one_universe_source(client: TestClient):
    resp = client.post(
        "/api/portfolio/backtest",
        json={
            "sleeves": [
                {
                    "name": "bad-sleeve",
                    "code": EQUAL_WEIGHT_CODE,
                    "symbols": ["AAA"],
                    "universe_index": "TEST_INDEX",
                    "weight": 1.0,
                }
            ],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 422
