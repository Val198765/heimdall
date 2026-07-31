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
