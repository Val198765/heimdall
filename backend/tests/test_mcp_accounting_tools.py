"""MCP accounting-engine tool tests -- hermetic via a synthetic source and isolated run store.

The accounting tools run the real ledger-backed service (through a fake in-memory source
injected by monkeypatching `app.accounting.service.run_accounting_backtest`), persist via the
same `app.api.accounting._finalize_run` path, and read back from a temp SQLite run store.
No live Norgate dependency.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import zipfile
from decimal import Decimal

import pandas as pd
import pytest
from mcp.server.fastmcp import FastMCP

from app.accounting import run_store
from app.accounting import service as accounting_service
from app.accounting.instruments import AssetClass, Instrument
from app.core import settings_store
from app.core.settings_store import EngineSettings
from app.mcp import tools_read
from app.mcp.server import build_mcp

CODE = """
def on_rebalance(snapshot):
    return {"AAA": 0.5, "BBB": 0.5}
"""

ACCOUNTING_TOOL_NAMES = {
    "run_accounting_backtest",
    "get_latest_accounting_run",
    "get_accounting_holdings",
    "get_accounting_ledger",
    "get_accounting_events",
    "export_accounting_fact_sheet",
}


def _frame(days, closes, volume=5_000_000):
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "adj_open": closes,
            "adj_high": closes,
            "adj_low": closes,
            "adj_close": closes,
            "volume": [volume] * len(days),
            "dividend": [0.0] * len(days),
            "split_factor": [1.0] * len(days),
        },
        index=pd.DatetimeIndex(days),
    )


class FakeSource:
    """In-memory double matching the NorgateLiveSource methods the service calls."""

    def __init__(self, days):
        self.days = days

    def index_roster(self, index_name):
        return ["AAA", "BBB"]

    def load_bars_bulk(self, symbols, start, end):
        return {
            s: _frame(self.days, [10.0 + i for i in range(len(self.days))])
            for s in symbols
        }

    def load_instruments_bulk(self, symbols):
        return {
            s: Instrument(s, AssetClass.EQUITY, "USD", tick_size=Decimal("0.01"))
            for s in symbols
        }

    def load_index_membership(self, index_name, symbols, start, end):
        return {d.date(): {"AAA", "BBB"} for d in self.days}

    def load_fx_series(self, pairs, start, end):
        return {}

    def index_benchmark(self, index_name):
        return {
            "symbol": "$SYNTHTR",
            "name": "Synthetic Index (total return index)",
            "kind": "total_return_index",
        }

    def fetch_bars(self, symbol, start, end):
        if symbol == "$SYNTHTR":
            closes = [100.0 * (1.002 ** i) for i in range(len(self.days))]
            return _frame(self.days, closes)
        return _frame(self.days, [1.0] * len(self.days))


@pytest.fixture
def mcp() -> FastMCP:
    return build_mcp()


@pytest.fixture
def accounting_env(tmp_path, monkeypatch):
    """Isolated settings + run store, and a synthetic source wired into the service."""
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", tmp_path / "settings.json")
    settings = EngineSettings(
        base_currency="USD",
        aum=100_000.0,
        rebalance_frequency="daily",
        max_gross_leverage=1.0,
        min_cash_pct=0.0,
        auction_spread_bps=0.0,
        slippage_bps=0.0,
        impact_bps=0.0,
        commission_per_share=0.0,
        min_commission=0.0,
        commission_bps=0.0,
        min_adv_dollars=0.0,
        mer_annual=0.0,
        cash_parking_spread=0.0,
        financing_spread=0.0,
    )
    (tmp_path / "settings.json").write_text(settings.model_dump_json())
    monkeypatch.setattr(run_store, "RUNS_DB_PATH", tmp_path / "accounting_runs.sqlite")

    days = list(pd.bdate_range("2025-01-02", periods=12))
    source = FakeSource(days)
    real_run = accounting_service.run_accounting_backtest

    def fake_run(request, *, source=None, progress_cb=None):
        return real_run(request, source=injected_source, progress_cb=progress_cb)

    injected_source = source
    monkeypatch.setattr(tools_read.accounting_service, "run_accounting_backtest", fake_run)
    return days, source


def _call(mcp: FastMCP, name: str, arguments: dict) -> dict:
    contents = asyncio.run(mcp.call_tool(name, arguments))
    if not contents:
        return {}
    return json.loads(contents[0].text)


def test_accounting_tools_are_registered_in_read_tools(mcp: FastMCP):
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert ACCOUNTING_TOOL_NAMES <= names
    assert ACCOUNTING_TOOL_NAMES <= set(tools_read.READ_TOOLS)


def test_run_accounting_backtest_and_latest_run_reads(accounting_env, mcp):
    days, _source = accounting_env
    start = days[0].date().isoformat()
    end = days[-1].date().isoformat()

    body = _call(
        mcp,
        "run_accounting_backtest",
        {
            "code": CODE,
            "symbols": ["AAA", "BBB"],
            "start": start,
            "end": end,
            "name": "MCP Accounting Run",
        },
    )
    assert body["ok"] is True, body.get("error")
    run_id = body["run_id"]
    assert run_id
    assert body["summary"]["final_nav"] > 0
    assert "sharpe" in body["summary"]
    assert body["benchmark"] is None
    assert body["fills_count"] > 0
    assert body["rejected_count"] >= 0
    assert body["events_count"] >= 0
    assert body["diagnostics"]["strategy_runner"]["total_rebalance_days"] >= 1

    stored = run_store.get_latest_run()
    assert stored is not None
    assert stored["run_id"] == run_id
    assert stored["kind"] == "backtest"
    assert stored["name"] == "MCP Accounting Run"

    latest = _call(mcp, "get_latest_accounting_run", {})
    assert latest["run_id"] == run_id
    assert latest["name"] == "MCP Accounting Run"
    assert latest["summary"]["final_nav"] == body["summary"]["final_nav"]
    assert latest["result"]["fills_count"] == body["fills_count"]
    assert latest["benchmark"] is None

    holdings = _call(mcp, "get_accounting_holdings", {})
    assert holdings["run_id"] == run_id
    assert holdings["dates"]
    assert holdings["date"] == holdings["dates"][-1]
    assert {p["symbol"] for p in holdings["positions"]} == {"AAA", "BBB"}
    assert holdings["cash"]
    assert holdings["margin"]

    first_date = holdings["dates"][0]
    dated = _call(mcp, "get_accounting_holdings", {"date": first_date})
    assert dated["date"] == first_date

    ledger = _call(mcp, "get_accounting_ledger", {"page": 1, "page_size": 5})
    assert ledger["run_id"] == run_id
    assert ledger["total"] > 0
    assert len(ledger["entries"]) <= 5
    assert ledger["accounts"]
    first_entry = ledger["entries"][0]
    assert abs(sum(p["base_amount"] for p in first_entry["postings"])) < 0.01

    account_prefix = ledger["accounts"][0].split(":")[0]
    filtered = _call(
        mcp,
        "get_accounting_ledger",
        {
            "date_from": start,
            "date_to": end,
            "account": account_prefix,
            "page": 1,
            "page_size": 200,
        },
    )
    assert filtered["total"] >= 1

    events = _call(mcp, "get_accounting_events", {})
    assert events["run_id"] == run_id
    assert isinstance(events["events"], list)
    assert len(events["events"]) == body["events_count"]

    pdf = _call(mcp, "export_accounting_fact_sheet", {"format": "pdf"})
    assert pdf["media_type"] == "application/pdf"
    assert pdf["filename"] == f"heimdall_{run_id}_factsheet.pdf"
    assert base64.b64decode(pdf["base64"])[:5] == b"%PDF-"

    pdf_fact = _call(
        mcp, "export_accounting_fact_sheet", {"format": "pdf", "template": "fact_sheet"}
    )
    assert pdf_fact["media_type"] == "application/pdf"
    assert pdf_fact["filename"] == f"heimdall_{run_id}_factsheet.pdf"
    assert base64.b64decode(pdf_fact["base64"])[:5] == b"%PDF-"

    pdf_ic = _call(
        mcp, "export_accounting_fact_sheet", {"format": "pdf", "template": "ic_pack"}
    )
    assert pdf_ic["filename"] == f"heimdall_{run_id}_ic_pack.pdf"
    assert base64.b64decode(pdf_ic["base64"])[:5] == b"%PDF-"

    bad_template = _call(
        mcp, "export_accounting_fact_sheet", {"format": "pdf", "template": "unknown"}
    )
    assert "template" in bad_template["error"].lower()

    csv_export = _call(mcp, "export_accounting_fact_sheet", {"format": "csv"})
    assert csv_export["media_type"] == "application/zip"
    assert csv_export["filename"] == f"heimdall_{run_id}.zip"
    zf = zipfile.ZipFile(io.BytesIO(base64.b64decode(csv_export["base64"])))
    names = set(zf.namelist())
    assert f"{run_id}_holdings.csv" in names
    assert f"{run_id}_ledger.csv" in names

    excel = _call(mcp, "export_accounting_fact_sheet", {"format": "excel"})
    assert excel["media_type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert excel["filename"] == f"heimdall_{run_id}.xlsx"
    assert base64.b64decode(excel["base64"])[:2] == b"PK"

    bad_format = _call(mcp, "export_accounting_fact_sheet", {"format": "xml"})
    assert "error" in bad_format


def test_run_accounting_backtest_universe_index_returns_benchmark_summary(
    accounting_env, mcp
):
    days, _source = accounting_env
    body = _call(
        mcp,
        "run_accounting_backtest",
        {
            "code": CODE,
            "universe_index": "Synthetic Index",
            "start": days[0].date().isoformat(),
            "end": days[-1].date().isoformat(),
            "rebalance_frequency": "weekly",
        },
    )
    assert body["ok"] is True, body.get("error")
    benchmark = body["benchmark"]
    assert benchmark is not None
    assert set(benchmark) == {"symbol", "name", "kind", "metrics", "comparison"}
    assert benchmark["symbol"] == "$SYNTHTR"
    assert benchmark["name"] == "Synthetic Index (total return index)"
    assert benchmark["kind"] == "total_return_index"
    assert "annualized_return" in benchmark["metrics"]
    assert "information_ratio" in benchmark["comparison"]

    latest = _call(mcp, "get_latest_accounting_run", {})
    assert latest["run_id"] == body["run_id"]
    assert latest["benchmark"]["symbol"] == "$SYNTHTR"
    assert latest["result"]["benchmark"]["kind"] == "total_return_index"


def test_run_accounting_backtest_categorizes_validation_failures(mcp: FastMCP):
    base = {
        "code": CODE,
        "start": "2025-01-02",
        "end": "2025-01-10",
    }

    neither = _call(mcp, "run_accounting_backtest", base)
    assert neither["ok"] is False
    assert neither["error_code"] == "universe_source_missing"
    assert "neither" in neither["error"].lower()
    assert "exactly one" in neither["error"].lower()

    both = _call(
        mcp,
        "run_accounting_backtest",
        {**base, "symbols": ["AAA"], "universe_index": "SPX"},
    )
    assert both["ok"] is False
    assert both["error_code"] == "universe_source_conflict"
    assert "both" in both["error"].lower()

    bad_date = _call(
        mcp,
        "run_accounting_backtest",
        {**base, "symbols": ["AAA"], "start": "not-a-date"},
    )
    assert bad_date["ok"] is False
    assert bad_date["error_code"] == "invalid_date"

    bad_range = _call(
        mcp,
        "run_accounting_backtest",
        {**base, "symbols": ["AAA"], "start": "2025-01-10", "end": "2025-01-02"},
    )
    assert bad_range["ok"] is False
    assert bad_range["error_code"] == "invalid_date_range"

    bad_freq = _call(
        mcp,
        "run_accounting_backtest",
        {**base, "symbols": ["AAA"], "rebalance_frequency": "hourly"},
    )
    assert bad_freq["ok"] is False
    assert bad_freq["error_code"] == "invalid_rebalance_frequency"

    bad_lookback = _call(
        mcp,
        "run_accounting_backtest",
        {**base, "symbols": ["AAA"], "lookback_days": -5},
    )
    assert bad_lookback["ok"] is False
    assert bad_lookback["error_code"] == "invalid_lookback"


def test_run_accounting_backtest_surfaces_service_failures(accounting_env, mcp, monkeypatch):
    def boom(_request, **_kwargs):
        raise RuntimeError("synthetic engine failure")

    monkeypatch.setattr(tools_read.accounting_service, "run_accounting_backtest", boom)
    body = _call(
        mcp,
        "run_accounting_backtest",
        {
            "code": CODE,
            "symbols": ["AAA"],
            "start": "2025-01-02",
            "end": "2025-01-10",
        },
    )
    assert body["ok"] is False
    assert body["error_code"] == "run_failed"
    assert "synthetic engine failure" in body["error"]
    assert body["run_id"] is None
    assert body["fills_count"] == 0


def test_accounting_read_tools_report_missing_latest_run(tmp_path, monkeypatch, mcp):
    monkeypatch.setattr(run_store, "RUNS_DB_PATH", tmp_path / "does-not-exist.sqlite")

    for tool, args in (
        ("get_latest_accounting_run", {}),
        ("get_accounting_holdings", {}),
        ("get_accounting_ledger", {}),
        ("get_accounting_events", {}),
        ("export_accounting_fact_sheet", {"format": "pdf"}),
    ):
        result = _call(mcp, tool, args)
        assert "error" in result
        assert "No accounting run" in result["error"]

    # Format validation is independent of whether a run exists.
    invalid = _call(mcp, "export_accounting_fact_sheet", {"format": "docx"})
    assert "format" in invalid["error"].lower()
