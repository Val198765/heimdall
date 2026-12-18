"""Run artifacts: daily holdings, ledger browsing, CSV/Excel/PDF exports."""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.accounting import run_store
from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import AssetClass, Instrument
from app.accounting.simulator import AccountingBacktestEngine, SimulationConfig
from app.api.accounting import _serialize_result
from app.core.settings_store import EngineSettings


def _make_result():
    days = list(pd.bdate_range("2025-01-02", periods=4))
    def bars(closes, divs=None):
        return pd.DataFrame({
            "open": closes, "high": closes, "low": closes, "close": closes,
            "volume": [5_000_000.0] * len(days),
            "dividend": divs or [0.0] * len(days),
            "split_factor": [1.0] * len(days),
        }, index=pd.DatetimeIndex(days))
    inst = Instrument("AAA", AssetClass.EQUITY, "USD", tick_size=Decimal("0.01"))
    cfg = SimulationConfig(
        base_currency="USD", initial_capital=100_000, auto_repay_margin=False,
        cash_sweep_enabled=True, short_collateral_ratio=1.02,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    res = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 0.5}},
        trading_days=days,
        bars_by_symbol={"AAA": bars([10.0, 10.0, 10.5, 10.5], [0, 0.25, 0, 0])},
        instruments={"AAA": inst},
        policy_rates={"USD": pd.Series([0.05] * 4, index=days)},
    )
    return res, days


def test_run_store_and_export_endpoints(client: TestClient, monkeypatch, tmp_path):
    monkeypatch.setattr(run_store, "RUNS_DB_PATH", tmp_path / "runs.sqlite")
    res, days = _make_result()
    payload = _serialize_result(res)
    pnl = payload.model_dump()["pnl_attribution"]
    assert pnl["components"]
    assert sum(c["amount"] for c in pnl["components"]) == pytest.approx(pnl["net_pnl"], abs=0.01)
    assert (
        pnl["reconciliation"]["opening_capital"] + pnl["net_pnl"]
        == pytest.approx(pnl["reconciliation"]["ending_nav"], abs=0.01)
    )
    assert pnl["reconciliation"]["difference"] == pytest.approx(0.0, abs=0.01)
    assert any(c["key"] == "unrealized_gain" for c in pnl["components"])
    assert any(item["key"] == "margin_loan" for item in pnl["liabilities"])
    assert any(item["key"] == "securities_long" for item in pnl["assets"])
    assert pnl["total_assets"] == pytest.approx(
        pnl["total_liabilities"] + pnl["net_assets"], abs=0.01
    )
    assert pnl["net_assets"] == pytest.approx(pnl["reconciliation"]["ending_nav"], abs=0.01)
    assert pnl["equity"]["total_equity"] == pytest.approx(pnl["net_assets"], abs=0.01)
    assert pnl["balance_sheet_check"] == pytest.approx(0.0, abs=0.01)
    run_id = run_store.save_run(
        res, kind="backtest", name="Test Run", serialized=payload.model_dump(),
        request={"symbols": ["AAA"]}, settings=EngineSettings().model_dump(),
    )
    assert run_id

    # No run-history archive/list endpoint: only the latest run's artifacts are retained.
    assert client.get("/api/accounting/runs").status_code == 404

    detail = client.get(f"/api/accounting/runs/{run_id}")
    assert detail.status_code == 200 and detail.json()["name"] == "Test Run"

    holdings = client.get(f"/api/accounting/runs/{run_id}/holdings", params={"date": days[1].date().isoformat()})
    body = holdings.json()
    assert body["date"] == days[1].date().isoformat()
    assert body["positions"][0]["symbol"] == "AAA"
    assert body["positions"][0]["quantity"] == float(res.fills[0].quantity)
    cash_ccy = {c["currency"]: c for c in body["cash"]}
    assert cash_ccy["USD"]["parked_cash"] > 0
    usd_cash = cash_ccy["USD"]
    assert usd_cash["total_cash"] == pytest.approx(
        usd_cash["operating_cash"] + usd_cash["parked_cash"]
    )
    assert usd_cash["unrestricted_operating_cash"] == pytest.approx(
        usd_cash["operating_cash"] - usd_cash["restricted_cash"]
    )
    assert usd_cash["free_cash"] == pytest.approx(
        usd_cash["unrestricted_operating_cash"] + usd_cash["parked_cash"]
    )
    assert usd_cash["total_cash_base"] == pytest.approx(usd_cash["total_base"])

    events = client.get(f"/api/accounting/runs/{run_id}/events").json()["events"]
    assert any(e.get("event") == "dividend" for e in events)

    ledger = client.get(f"/api/accounting/runs/{run_id}/ledger", params={"page_size": 200}).json()
    assert ledger["total"] > 0
    assert any("dividend" in e["description"].lower() for e in ledger["entries"])
    assert all(abs(sum(p["base_amount"] for p in e["postings"])) < 0.01 for e in ledger["entries"])
    accounts = ledger["accounts"]
    assert any(a.startswith("asset:parked_cash") for a in accounts)

    trades = client.get(f"/api/accounting/runs/{run_id}/trades").json()
    assert len(trades["fills"]) == 1

    csv_resp = client.get(f"/api/accounting/runs/{run_id}/export", params={"format": "csv"})
    assert csv_resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(csv_resp.content))
    names = set(zf.namelist())
    assert f"{run_id}_holdings.csv" in names
    assert f"{run_id}_ledger.csv" in names
    assert f"{run_id}_events.csv" in names
    assert f"{run_id}_nav.csv" in names

    xlsx_resp = client.get(f"/api/accounting/runs/{run_id}/export", params={"format": "excel"})
    assert xlsx_resp.status_code == 200
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content), read_only=True)
    assert {"Summary", "NAV", "Daily Holdings", "Ledger"} <= set(wb.sheetnames)

    pdf_resp = client.get(f"/api/accounting/runs/{run_id}/export", params={"format": "pdf"})
    assert pdf_resp.status_code == 200
    assert pdf_resp.content[:5] == b"%PDF-"
    assert len(pdf_resp.content) > 10_000
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(pdf_resp.content))
    text = " ".join(
        " ".join((page.extract_text() or "").split()) for page in reader.pages
    )
    assert len(reader.pages) >= 5
    assert "SIMULATED / HYPOTHETICAL PERFORMANCE" in text
    assert "Executive Summary" in text
    assert "Performance Review" in text
    assert "Monthly portfolio returns" in text
    assert "Methodology and Accounting Assumptions" in text
    assert "Important Information" in text
    assert "Cash definitions." in text or "Definitions." in text


def test_new_run_replaces_previous_run_artifacts(monkeypatch, tmp_path):
    monkeypatch.setattr(run_store, "RUNS_DB_PATH", tmp_path / "runs.sqlite")
    res, _days = _make_result()
    payload = _serialize_result(res).model_dump()
    first_id = run_store.save_run(res, kind="backtest", name="First", serialized=payload)
    second_id = run_store.save_run(res, kind="backtest", name="Second", serialized=payload)
    assert first_id != second_id
    assert run_store.get_run(first_id) is None
    assert run_store.get_run(second_id)["name"] == "Second"


def test_holdings_exposes_per_short_cash_subaccounts(client: TestClient, monkeypatch, tmp_path):
    monkeypatch.setattr(run_store, "RUNS_DB_PATH", tmp_path / "runs.sqlite")
    days = list(pd.bdate_range("2025-01-02", periods=4))
    bars = pd.DataFrame({
        "open": [10.0] * 4, "high": [10.0] * 4, "low": [10.0] * 4, "close": [10.0] * 4,
        "volume": [5_000_000.0] * 4, "dividend": [0.0] * 4, "split_factor": [1.0] * 4,
    }, index=pd.DatetimeIndex(days))
    inst = Instrument("AAA", AssetClass.EQUITY, "USD", tick_size=Decimal("0.01"))
    cfg = SimulationConfig(
        initial_capital=100_000, auto_repay_margin=False, cash_sweep_enabled=False,
        short_collateral_ratio=1.02,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    res = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": -0.5}},
        trading_days=days,
        bars_by_symbol={"AAA": bars},
        instruments={"AAA": inst},
    )
    payload = _serialize_result(res)
    run_id = run_store.save_run(
        res, kind="backtest", name="Short Subaccount Run", serialized=payload.model_dump()
    )
    body = client.get(f"/api/accounting/runs/{run_id}/holdings").json()
    sub = body["cash_subaccounts"]
    assert len(sub) == 1
    assert sub[0]["kind"] == "short_collateral"
    assert sub[0]["symbol"] == "AAA"
    assert sub[0]["account"] == "asset:short_collateral:AAA"
    assert sub[0]["balance_local"] == pytest.approx(51_000.0)
    assert sub[0]["balance_base"] == pytest.approx(51_000.0)
    usd = body["cash"][0]
    assert usd["restricted_cash"] == pytest.approx(51_000.0)
    assert usd["free_cash"] == pytest.approx(usd["operating_cash"] + usd["parked_cash"])
    assert usd["total_cash"] == pytest.approx(
        usd["operating_cash"] + usd["parked_cash"] + usd["restricted_cash"]
    )


def test_pdf_report_template_selector_and_focused_sections(
    client: TestClient, monkeypatch, tmp_path
):
    import io

    from pypdf import PdfReader

    monkeypatch.setattr(run_store, "RUNS_DB_PATH", tmp_path / "runs.sqlite")
    res, _days = _make_result()
    payload = _serialize_result(res)
    run_id = run_store.save_run(
        res, kind="backtest", name="Template Run", serialized=payload.model_dump(),
        request={"symbols": ["AAA"]}, settings=EngineSettings().model_dump(),
    )

    cases = [
        (
            "board_review", 10,
            [
                "SIMULATED / HYPOTHETICAL PERFORMANCE", "Executive Summary", "Performance Review",
                "Returns & Calendar Analysis", "Risk & Exposure Analytics",
                "Portfolio Composition & Holdings", "Cash, Collateral & Financing Operations",
                "Trading Activity, Costs & Operations", "P&L attribution & NAV reconciliation",
                "Net P&L / retained earnings (sum)", "Total assets", "Stocks & securities (long)",
                "Total liabilities", "NAV / net assets (assets - liabilities)", "Total equity / NAV",
                "Balance-sheet check (must equal 0)", "Rejected orders by reason",
                "Sample rejected orders", "Methodology and Accounting Assumptions",
                "Key Risks, Governance & Implementation", "Important Information", "Cash definitions.",
                "Monthly portfolio returns",
            ],
        ),
        (
            "ic_pack", 4,
            [
                "Executive Summary", "Performance Review & Returns", "Portfolio, Cash & Costs",
                "P&L attribution & NAV reconciliation", "Net P&L (sum)",
                "Total assets", "Total liabilities", "NAV / net assets",
                "Total equity / NAV", "Balance-sheet check",
                "Risks, Governance & Important Information", "Important Information",
                "Methodology and Accounting Assumptions", "SIMULATED / HYPOTHETICAL PERFORMANCE",
            ],
        ),
        (
            "fact_sheet", 1,
            [
                "STRATEGY FACT SHEET", "Performance (%)", "Monthly portfolio returns (%)",
                "Key facts", "Important Information", "SIMULATED / HYPOTHETICAL PERFORMANCE",
            ],
        ),
    ]
    for template, expected_pages, required_text in cases:
        resp = client.get(
            f"/api/accounting/runs/{run_id}/export",
            params={"format": "pdf", "template": template},
        )
        assert resp.status_code == 200, (template, resp.text[:300])
        assert resp.headers["content-type"] == "application/pdf"
        assert resp.content[:5] == b"%PDF-"
        reader = PdfReader(io.BytesIO(resp.content))
        assert len(reader.pages) == expected_pages, template
        text = " ".join(
            " ".join((page.extract_text() or "").split()) for page in reader.pages
        )
        for needle in required_text:
            assert needle in text, (template, needle)

    bad = client.get(
        f"/api/accounting/runs/{run_id}/export",
        params={"format": "pdf", "template": "not-a-template"},
    )
    assert bad.status_code == 422
