"""MCP tool tests -- exercise the read-only MCP server against the same FakeFeed fixtures the
API tests use (see docs/AUDIT_PLAN.md §8: extend conftest fixtures to cover MCP tool tests).

The MCP server builds tools over the API modules' `default_feed` singletons, so the same
monkeypatching conftest applies to API routes works here. We drive tools directly through
`FastMCP.call_tool` (no client transport needed) so tests stay hermetic and fast.
"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from mcp.server.fastmcp import FastMCP

from app.mcp import tools_read
from app.mcp.server import build_mcp

EQUAL_WEIGHT_CODE = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""


def _call(mcp: FastMCP, name: str, arguments: dict) -> dict:
    contents = asyncio.run(mcp.call_tool(name, arguments))
    # FastMCP emits zero Content objects for an empty-list tool result -- treat as `[]`.
    if not contents:
        return []
    return json.loads(contents[0].text)


@pytest.fixture
def mcp() -> FastMCP:
    return build_mcp()


def test_registers_read_tools_only(mcp: FastMCP):
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    expected = {
        "list_strategies", "get_strategy", "list_portfolios", "get_portfolio", "get_settings",
        "get_data_coverage", "list_universes", "search_symbols",
        "run_backtest", "get_backtest_result",
        "run_portfolio_backtest", "run_saved_portfolio_backtest",
        "get_portfolio_backtest_result",
        "optimize_portfolio", "get_optimize_result",
        "run_strategy", "get_tear_sheet",
    }
    assert expected <= names
    # No write/live tools by default (gated behind HEIMDALL_MCP_ENABLE_WRITE_TOOLS /
    # HEIMDALL_MCP_ENABLE_LIVE_TOOLS).
    assert "save_strategy" not in names
    assert "get_live_account" not in names


def test_registers_resources_and_prompt(mcp: FastMCP):
    uris = {str(r.uri) for r in asyncio.run(mcp.list_resources())}
    assert {"heimdall://strategies", "heimdall://settings", "heimdall://data-coverage"} <= uris
    prompts = {p.name for p in asyncio.run(mcp.list_prompts())}
    assert "summarize-strategy" in prompts


def test_list_strategies_empty_when_none_saved(mcp: FastMCP, tmp_path, monkeypatch):
    monkeypatch.setattr(tools_read.strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    result = _call(mcp, "list_strategies", {})
    assert result == {"strategies": []}


def test_list_portfolios_and_get_portfolio(mcp: FastMCP, tmp_path, monkeypatch):
    saved = {
        "id": "p1",
        "name": "Test Blend",
        "benchmark_symbol": "SPY",
        "compare_benchmark_symbols": [],
        "sleeves": [
            {"name": "A", "code": "def on_rebalance(s): return {}",
             "symbols": ["AAA"], "universe_index": None, "weight": 0.5,
             "enforce_membership_eligibility": False, "layer_type": "alpha"}
        ],
    }
    monkeypatch.setattr(tools_read.portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")
    # _save_all expects SavedPortfolio models; write the file directly to stay hermetic.
    (tmp_path / "portfolios.json").write_text(
        tools_read.portfolio_store.json.dumps([saved], indent=2)
    )

    listed = _call(mcp, "list_portfolios", {})
    assert listed == {"portfolios": [saved]}

    got = _call(mcp, "get_portfolio", {"portfolio_id": "p1"})
    assert got["name"] == "Test Blend"
    assert got["sleeves"][0]["weight"] == 0.5

    missing = _call(mcp, "get_portfolio", {"portfolio_id": "nope"})
    assert "error" in missing


def test_search_symbols_prefix_filter(mcp: FastMCP, monkeypatch, tmp_path):
    # FakeFeed doesn't drive the symbols endpoint (it reads the cache manifest) -- patch the
    # manifest file the handler reads so this stays hermetic.
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"prices": {
        "AAPL": {"last_date": "2026-08-01"}, "MSFT": {"last_date": "2026-08-01"},
        "AMD": {"last_date": "2026-08-01"},
    }}))
    monkeypatch.setattr(tools_read.symbols_api, "MANIFEST_PATH", manifest)
    result = _call(mcp, "search_symbols", {"q": "A", "limit": 10})
    assert result["symbols"] == ["AAPL", "AMD"]


def test_run_strategy_returns_weights(client):
    """The MCP server is built from the API modules' `default_feed` -- the `client` fixture
    monkeypatches exactly those names, so a real strategy run is hermetic."""
    mcp = build_mcp()
    body = _call(mcp, "run_strategy", {
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA", "BBB"],
        "start": "2024-01-01",
        "end": "2024-02-15",
    })
    assert body["ok"] is True
    assert body["results"], "expected at least one rebalance day"
    first = body["results"][0]["weights"]
    assert set(first) == {"AAA", "BBB"}
    assert abs(first["AAA"] - 0.5) < 1e-9


def test_run_backtest_job_flow(client):
    mcp = build_mcp()
    started = _call(mcp, "run_backtest", {
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA", "BBB"],
        "benchmark_symbol": "SPY",
        "start": "2024-01-01",
        "end": "2024-02-15",
    })
    assert started["status"] == "running"
    assert started["job_id"]

    # Poll to completion.
    body = None
    for _ in range(200):
        body = _call(mcp, "get_backtest_result", {"job_id": started["job_id"]})
        if body["status"] in ("done", "error"):
            break
        asyncio.run(asyncio.sleep(0.02))

    assert body["status"] == "done", body.get("error")
    result = body["result"]
    assert result["ok"] is True
    assert result["net_metrics"] is not None
    assert result["net_metrics"]["sharpe"] is not None


def test_second_compute_job_is_refused_while_one_is_running(client, monkeypatch):
    # Hold the compute slot by faking an in-flight job (the real one completes too fast to
    # overlap deterministically).
    monkeypatch.setattr(tools_read, "_active_compute_job_id", "fake-running-job")
    mcp = build_mcp()
    try:
        result = _call(mcp, "run_backtest", {
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        })
        assert "already running" in result.get("error", "")
    finally:
        monkeypatch.setattr(tools_read, "_active_compute_job_id", None)


def test_get_tear_sheet_returns_base64_pdf(client):
    mcp = build_mcp()
    body = _call(mcp, "get_tear_sheet", {
        "format": "pdf",
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA", "BBB"],
        "benchmark_symbol": "SPY",
        "start": "2024-01-01",
        "end": "2024-02-15",
    })
    assert "error" not in body, body.get("error")
    assert body["media_type"] == "application/pdf"
    pdf_bytes = base64.b64decode(body["base64"])
    assert pdf_bytes[:5] == b"%PDF-"
    assert b"/Type /Page" in pdf_bytes


def test_run_saved_portfolio_backtest_runs_the_saved_sleeves(client, tmp_path, monkeypatch):
    """A saved portfolio's sleeves (not inline dicts) drive the backtest -- the MCP server
    loads it from the portfolio store and runs it as a job."""
    saved = {
        "id": "p-blend",
        "name": "FakeFeed Blend",
        "benchmark_symbol": "SPY",
        "compare_benchmark_symbols": [],
        "sleeves": [
            {"name": "A", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"],
             "universe_index": None, "weight": 0.6,
             "enforce_membership_eligibility": False, "layer_type": "alpha"},
            {"name": "B", "code": "def on_rebalance(s): return {'AAA': 1.0}",
             "symbols": ["AAA"], "universe_index": None, "weight": 0.4,
             "enforce_membership_eligibility": False, "layer_type": "alpha"},
        ],
    }
    monkeypatch.setattr(tools_read.portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")
    (tmp_path / "portfolios.json").write_text(
        tools_read.portfolio_store.json.dumps([saved], indent=2)
    )

    mcp = build_mcp()
    started = _call(mcp, "run_saved_portfolio_backtest", {
        "portfolio_id": "p-blend",
        "start": "2024-01-01",
        "end": "2024-02-15",
    })
    assert started["status"] == "running", started
    assert started["job_id"]

    body = None
    for _ in range(200):
        body = _call(mcp, "get_portfolio_backtest_result", {"job_id": started["job_id"]})
        if body["status"] in ("done", "error"):
            break
        asyncio.run(asyncio.sleep(0.02))

    assert body["status"] == "done", body.get("error")
    result = body["result"]
    assert result["ok"] is True
    assert result["net_metrics"] is not None
    # Two sleeves blended at 0.6/0.4 -- capital allocation leverage should reflect both.
    assert result["capital_allocation_leverage"] is not None


def test_run_saved_portfolio_backtest_rejects_unknown_id(mcp: FastMCP, tmp_path, monkeypatch):
    monkeypatch.setattr(tools_read.portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")
    (tmp_path / "portfolios.json").write_text("[]")
    result = _call(mcp, "run_saved_portfolio_backtest", {
        "portfolio_id": "does-not-exist",
        "start": "2024-01-01",
        "end": "2024-02-15",
    })
    assert "error" in result
