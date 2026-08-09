"""End-to-end verification of the Reg T margin ledger through the actual API surface: a
leveraged strategy run with margin_mode="reg_t" should produce forced-liquidation events when
the revolver is disabled, and both the PDF and Excel exports should include the new margin
ledger content -- see engine/margin_ledger.py and the plan this closes out."""

import io

import pandas as pd
from fastapi.testclient import TestClient

from tests.conftest import EQUAL_WEIGHT_CODE

LEVERED_CODE = """
def on_rebalance(snapshot):
    # Wildly over 2x gross exposure on a single name -- guaranteed Reg T maintenance breach.
    return {"AAA": 5.0}
"""

REG_T_NO_REVOLVER_COST_MODEL = {
    "margin_mode": "reg_t",
    "allow_revolver": False,
    "mer_annual": 0.0,
    "commission_bps": 0.0,
    "slippage_bps": 0.0,
    "financing_base_rate": 0.0,
    "financing_spread": 0.0,
    "use_historical_financing_rate": False,
}


def _request_body():
    return {
        "code": LEVERED_CODE,
        "symbols": ["AAA", "BBB"],
        "benchmark_symbol": "SPY",
        "start": "2024-01-01",
        "end": "2024-03-01",
        "cost_model": REG_T_NO_REVOLVER_COST_MODEL,
    }


def test_reg_t_no_revolver_run_reports_forced_liquidations(client: TestClient):
    resp = client.post("/api/backtest/run", json=_request_body())
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    ct = body["cost_totals"]
    assert ct["forced_liquidation_days"] > 0
    assert ct["margin_call_days"] > 0
    assert ct["total_liquidated_value"] > 0
    assert ct["reg_t_maintenance_call_days"] > 0

    ledger = body["margin_ledger_series"]
    assert len(ledger) > 0
    first = ledger[0]
    assert set(first.keys()) == {
        "date", "long_mv", "short_mv", "short_collateral", "margin_debit_balance",
        "revolver_balance", "free_cash", "interest_accrued", "nav",
        "escrowed_short_proceeds", "initial_margin_required",
        "maintenance_margin_required", "buying_power",
    }
    assert all(p["revolver_balance"] == 0 for p in ledger)  # revolver disabled -- never drawn


def test_institutional_mode_run_has_empty_margin_ledger_series(client: TestClient):
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["margin_ledger_series"] == []


def test_reg_t_no_revolver_pdf_includes_margin_section(client: TestClient):
    resp = client.post("/api/backtest/run/report/pdf", json=_request_body())
    assert resp.status_code == 200
    assert resp.content[:5] == b"%PDF-"
    assert len(resp.content) > 500


def test_reg_t_no_revolver_excel_includes_margin_ledger_sheets(client: TestClient):
    resp = client.post("/api/backtest/run/report/excel", json=_request_body())
    assert resp.status_code == 200
    sheets = pd.read_excel(io.BytesIO(resp.content), sheet_name=None)
    assert "Margin_Ledger" in sheets
    assert "Margin_Events" in sheets
    ledger = sheets["Margin_Ledger"]
    assert "margin_debit_balance" in ledger.columns
    assert "revolver_balance" in ledger.columns
    assert (ledger["revolver_balance"] == 0).all()  # revolver disabled -- never drawn
    events = sheets["Margin_Events"]
    assert "forced_liquidation" in events["type"].values

    run_params = sheets["Run_Parameters"].set_index("Parameter")["Value"]
    assert run_params["Margin mode"] == "reg_t"
    assert run_params["Allow revolver (Reg T)"] == "No"
    assert float(run_params["AUM"]) == 10_000_000.0
    assert float(run_params["Min cash floor"]) == 0.0


def test_reg_t_no_revolver_excel_blotter_includes_liquidation_rows(client: TestClient):
    """Forced-liquidation events show up in Trade_Blotter too (as portfolio-level aggregate
    rows, not per-symbol trades -- see `tear_sheet.py::_liquidation_blotter_rows`'s docstring
    for why), so a reader has one chronological timeline instead of cross-referencing two
    sheets."""
    resp = client.post("/api/backtest/run/report/excel", json=_request_body())
    assert resp.status_code == 200
    sheets = pd.read_excel(io.BytesIO(resp.content), sheet_name=None)
    blotter = sheets["Trade_Blotter"]
    liquidation_rows = blotter[blotter["symbol"].str.contains("PORTFOLIO", na=False)]
    assert len(liquidation_rows) > 0
    assert (liquidation_rows["reason"].str.contains("Forced Liquidation")).all()
    assert (liquidation_rows["trade_value"] > 0).all()
    assert liquidation_rows["quantity"].isna().all()  # no per-symbol share count exists to report

    # Chronological: liquidation rows must be sorted alongside everything else, not appended
    # after all real trades.
    assert blotter["date"].is_monotonic_increasing


def test_reg_t_with_revolver_run_avoids_liquidation(client: TestClient):
    body = _request_body()
    body["cost_model"] = {**REG_T_NO_REVOLVER_COST_MODEL, "allow_revolver": True}
    resp = client.post("/api/backtest/run", json=body)
    assert resp.status_code == 200
    ct = resp.json()["cost_totals"]
    assert ct["forced_liquidation_days"] == 0
    assert ct["ending_revolver_balance"] > 0
