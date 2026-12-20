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

from app.core import mcp_audit, pending_actions_store, portfolio_store, settings_store, strategy_store
from app.core.config import settings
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
        "list_strategies", "get_strategy", "list_portfolios", "get_portfolio",
        "list_projects", "get_project",
        "list_ml_models", "get_ml_model",
        "get_settings",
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
    assert "update_strategy" not in names
    assert "delete_strategy" not in names
    assert "update_settings" not in names
    assert "get_live_account" not in names


def test_registers_resources_and_prompt(mcp: FastMCP):
    uris = {str(r.uri) for r in asyncio.run(mcp.list_resources())}
    assert {
        "heimdall://strategies", "heimdall://projects", "heimdall://ml-models",
        "heimdall://settings", "heimdall://data-coverage",
    } <= uris
    prompts = {p.name for p in asyncio.run(mcp.list_prompts())}
    assert "summarize-strategy" in prompts


def test_list_strategies_empty_when_none_saved(mcp: FastMCP, tmp_path, monkeypatch):
    monkeypatch.setattr(tools_read.strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    result = _call(mcp, "list_strategies", {})
    assert result == {"strategies": []}


def test_list_and_get_ml_models(mcp: FastMCP, tmp_path, monkeypatch):
    from app.core import ml_model_store

    monkeypatch.setattr(ml_model_store, "ML_MODELS_PATH", tmp_path / "ml_models.json")
    ml_model_store.save_ml_model(
        "mcp-demo",
        {
            "model_type": "ridge",
            "label_column": "forward_return",
            "feature_columns": ["mom_5"],
            "params": {"alpha": 10.0, "fit_intercept": True},
            "scaler": {"mean": [0.0], "scale": [1.0]},
            "coef": [0.5],
            "intercept": 0.01,
        },
        description="MCP model read test",
    )
    listed = _call(mcp, "list_ml_models", {})
    assert [m["name"] for m in listed["models"]] == ["mcp-demo"]
    assert "artifact" not in listed["models"][0]
    got = _call(mcp, "get_ml_model", {"identifier": "mcp-demo"})
    assert got["artifact"]["coef"] == [0.5]
    assert "error" in _call(mcp, "get_ml_model", {"identifier": "missing"})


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


def test_search_symbols_prefix_filter(mcp: FastMCP, monkeypatch):
    class FakeResearch:
        def search(self, query, limit=20):
            return {"securities": [{"symbol": "AAPL"}, {"symbol": "AMD"}], "indices": []}

    monkeypatch.setattr(tools_read.symbols_api, "get_research_service", lambda: FakeResearch())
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


# ---------------------------------------------------------------------------
# Phase 2 -- write tools (gated behind HEIMDALL_MCP_ENABLE_WRITE_TOOLS)
# ---------------------------------------------------------------------------


def _enable_write_tools(monkeypatch) -> FastMCP:
    """Flag on + fresh server -- the default `mcp` fixture is built with the flag off."""
    monkeypatch.setattr(settings, "mcp_enable_write_tools", True)
    return build_mcp()


def test_write_tools_registered_when_flag_on(monkeypatch):
    mcp = _enable_write_tools(monkeypatch)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {
        "save_strategy", "update_strategy", "delete_strategy", "update_settings",
        "create_project", "update_project", "freeze_project",
        "deploy_project", "delete_project",
    } <= names


def test_mcp_project_read_write_helpers_work(tmp_path, monkeypatch):
    from app.core import project_store

    monkeypatch.setattr(project_store, "PROJECTS_PATH", tmp_path / "projects.json")
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    mcp = _enable_write_tools(monkeypatch)

    created = _call(mcp, "create_project", {
        "name": "MCP Project",
        "start": "2025-06-02",
        "end": "2026-12-15",
        "universe_index": "S&P TSX 60",
    })
    assert "error" not in created, created
    pid = created["id"]
    assert created["status"] == "building"
    listed = _call(mcp, "list_projects", {})
    assert [p["id"] for p in listed["projects"]] == [pid]
    got = _call(mcp, "get_project", {"project_id": pid})
    assert got["name"] == "MCP Project"
    assert "error" in _call(mcp, "get_project", {"project_id": "missing"})

    # OOS data remains hidden in MCP accounting runs while the project is building.
    oos = created["splits"]["oos"]
    blocked = _call(mcp, "run_accounting_backtest", {
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["RY.ca"],
        "start": oos["start"],
        "end": oos["end"],
        "project_id": pid,
        "split_stage": "oos",
    })
    assert blocked["ok"] is False
    assert blocked["error_code"] == "project_workflow_blocked"
    assert "OOS data is locked" in blocked["error"]

    # Dates immutable & delete works.
    locked_dates = _call(mcp, "update_project", {"project_id": pid, "name": "Renamed", "strategy_ids": []})
    assert locked_dates["name"] == "Renamed"
    deleted = _call(mcp, "delete_project", {"project_id": pid})
    assert deleted == {"ok": True}
    assert "error" in _call(mcp, "delete_project", {"project_id": pid})

    # Strategy write tool supports alpha/beta fund role.
    beta = _call(mcp, "save_strategy", {
        "name": "Beta Fund", "code": EQUAL_WEIGHT_CODE,
        "universe_index": "S&P TSX 60", "layer_type": "beta",
    })
    assert beta["layer_type"] == "beta"
    alpha = _call(mcp, "save_strategy", {
        "name": "Alpha Fund", "code": EQUAL_WEIGHT_CODE,
        "universe_index": "S&P TSX 60", "layer_type": "alpha",
    })
    assert alpha["layer_type"] == "alpha"


def test_write_tools_stay_out_when_flag_off(mcp: FastMCP):
    # Covered by test_registers_read_tools_only too; keep the explicit gate check readable.
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not {"save_strategy", "update_strategy", "delete_strategy", "update_settings"} & names


def test_save_update_delete_strategy_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    mcp = _enable_write_tools(monkeypatch)

    saved = _call(mcp, "save_strategy", {
        "name": "Momentum",
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA", "BBB"],
    })
    assert "error" not in saved, saved
    strategy_id = saved["id"]
    assert saved["name"] == "Momentum"
    assert saved["symbols"] == ["AAA", "BBB"]
    assert saved["universe_index"] is None

    # The library now contains it (same shape the read tool returns).
    listed = _call(mcp, "list_strategies", {})
    assert listed == {"strategies": [saved]}

    # Full-replace update (PUT semantics).
    updated = _call(mcp, "update_strategy", {
        "strategy_id": strategy_id,
        "name": "Momentum v2",
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA"],
    })
    assert "error" not in updated, updated
    assert updated["name"] == "Momentum v2"
    assert updated["symbols"] == ["AAA"]
    assert updated["id"] == strategy_id

    # Unknown id -> clean error, no audit entry for a failed mutation.
    missing = _call(mcp, "update_strategy", {
        "strategy_id": "nope",
        "name": "X",
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA"],
    })
    assert "error" in missing

    deleted = _call(mcp, "delete_strategy", {"strategy_id": strategy_id})
    assert deleted == {"ok": True}
    assert _call(mcp, "list_strategies", {}) == {"strategies": []}

    gone = _call(mcp, "delete_strategy", {"strategy_id": strategy_id})
    assert "error" in gone


def test_save_strategy_requires_exactly_one_universe_source(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    mcp = _enable_write_tools(monkeypatch)

    neither = _call(mcp, "save_strategy", {"name": "X", "code": EQUAL_WEIGHT_CODE})
    assert "error" in neither
    assert "exactly one" in neither["error"]

    both = _call(mcp, "save_strategy", {
        "name": "X",
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA"],
        "universe_index": "SPX",
    })
    assert "error" in both

    # Nothing was persisted by the rejected calls.
    assert _call(mcp, "list_strategies", {}) == {"strategies": []}


def test_update_settings_is_partial_and_curated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text(json.dumps({
        "aum": 5_000_000.0,
        "mer_annual": 0.005,
        "rebalance_frequency": "weekly",
    }))
    mcp = _enable_write_tools(monkeypatch)

    result = _call(mcp, "update_settings", {"aum": 9_999_999.0, "commission_bps": 2.5})
    assert "error" not in result, result
    assert result["aum"] == 9_999_999.0
    assert result["commission_bps"] == 2.5
    # Unpassed fields keep their current values.
    assert result["mer_annual"] == 0.005
    assert result["rebalance_frequency"] == "weekly"
    # And the persisted file reflects the partial update.
    persisted = json.loads((tmp_path / "settings.json").read_text())
    assert persisted["aum"] == 9_999_999.0
    assert persisted["rebalance_frequency"] == "weekly"


def test_update_settings_exposes_only_curated_fields(monkeypatch):
    # The tool schema only advertises the curated subset -- compliance-sensitive fields
    # (Reg-T margins, tax defaults) are not exposed to a client at all.
    mcp = _enable_write_tools(monkeypatch)
    schemas = {t.name: t.inputSchema for t in asyncio.run(mcp.list_tools())}
    assert schemas["update_settings"]["properties"].keys() == {
        "rebalance_frequency", "max_gross_leverage", "risk_free_rate",
        "aum", "commission_bps", "slippage_bps", "mer_annual",
        "financing_spread", "collateral_haircut", "short_borrow_bps",
        "margin_mode", "allow_revolver",
        "agent_base_url", "agent_model",  # Assistant provider (key stays UI/env-only)
    }


def test_write_tools_append_to_audit_log(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(mcp_audit, "MCP_AUDIT_PATH", tmp_path / "mcp_audit.jsonl")
    mcp = _enable_write_tools(monkeypatch)

    _call(mcp, "save_strategy", {
        "name": "Audited",
        "code": EQUAL_WEIGHT_CODE,
        "symbols": ["AAA"],
    })
    _call(mcp, "update_settings", {"aum": 123456.0})

    lines = (tmp_path / "mcp_audit.jsonl").read_text().strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["tool"] == "save_strategy"
    assert first["args"]["name"] == "Audited"
    assert first["operator"] == "mcp"
    assert "timestamp" in first
    second = json.loads(lines[1])
    assert second["tool"] == "update_settings"
    assert second["args"] == {"aum": 123456.0}


def test_update_settings_can_set_agent_provider(tmp_path, monkeypatch):
    """The Assistant provider base URL + model are part of the curated update_settings
    subset (the API key deliberately stays UI/env-only)."""
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", tmp_path / "settings.json")
    mcp = _enable_write_tools(monkeypatch)

    body = _call(mcp, "update_settings", {
        "agent_base_url": "http://localhost:11434/v1",
        "agent_model": "llama3.1",
    })
    assert body["agent_base_url"] == "http://localhost:11434/v1"

    loaded = settings_store.load_settings()
    assert loaded.agent_base_url == "http://localhost:11434/v1"
    assert loaded.agent_model == "llama3.1"
    # Untouched defaults are preserved.
    assert loaded.aum == settings_store.EngineSettings().aum


# ---------------------------------------------------------------------------
# Phase 3 -- live tools (gated behind HEIMDALL_MCP_ENABLE_LIVE_TOOLS). The two-step
# rule: preview_rebalance stages a pending action and NEVER places an order; only the human
# /api/agent/confirm endpoint can execute it. cancel_all_orders is remove-only + audited.
# There is deliberately no submit tool.
# ---------------------------------------------------------------------------


def _enable_live_tools(monkeypatch) -> FastMCP:
    monkeypatch.setattr(settings, "mcp_enable_live_tools", True)
    return build_mcp()


def test_live_tools_registered_when_flag_on(monkeypatch):
    mcp = _enable_live_tools(monkeypatch)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    # Live reads (Phase 1) + the Phase 3 preview/list/cancel tools.
    assert {
        "preview_rebalance", "list_pending_actions", "cancel_all_orders",
        "get_live_account", "get_live_blotter",
    } <= names
    # The two-step rule for placement holds: orders cannot be placed or modified via MCP.
    assert "submit_rebalance" not in names


def test_cancel_all_orders_is_remove_only_and_audited(
    client, fake_ibkr_adapter, monkeypatch, tmp_path
):
    """cancel_all_orders is the panic button: it removes every open order (and is audited)
    but can never place or modify one -- the submit tool simply doesn't exist."""
    monkeypatch.setattr(mcp_audit, "MCP_AUDIT_PATH", tmp_path / "mcp_audit.jsonl")
    mcp = _enable_live_tools(monkeypatch)

    body = _call(mcp, "cancel_all_orders", {})
    assert body["ok"] is True
    assert fake_ibkr_adapter.cancel_all_called is True

    lines = (tmp_path / "mcp_audit.jsonl").read_text().strip().splitlines()
    assert any(
        json.loads(line)["tool"] == "cancel_all_orders" for line in lines
    ), "the only broker-touching tool must be audited"


def test_preview_rebalance_stages_pending_action_without_submitting(
    client, fake_ibkr_adapter, monkeypatch, tmp_path
):
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")
    monkeypatch.setattr(
        pending_actions_store, "PENDING_ACTIONS_PATH", tmp_path / "pending_actions.json"
    )
    portfolio = portfolio_store.create_portfolio(
        portfolio_store.SavedPortfolio(
            name="MCP Live Blend",
            benchmark_symbol="SPY",
            sleeves=[
                portfolio_store.SavedPortfolioSleeve(
                    name="equal_weight", code=EQUAL_WEIGHT_CODE,
                    symbols=["AAA", "BBB"], weight=1.0,
                ),
            ],
        )
    )

    mcp = _enable_live_tools(monkeypatch)
    body = _call(mcp, "preview_rebalance", {"portfolio_id": portfolio.id})
    assert "error" not in body, body
    assert body["status"] == "pending"
    assert body["pending_action_id"]
    assert body["expires_at"]
    assert len(body["trades"]) == 2  # AAA + BBB
    assert body["estimated_cost"] >= 0.0
    # No order was placed -- the broker adapter was never asked to submit.
    assert fake_ibkr_adapter.submitted == []

    # The action is durably staged and visible to list_pending_actions.
    staged = pending_actions_store.get_pending_action(body["pending_action_id"])
    assert staged is not None and staged.status == "pending"
    listed = _call(mcp, "list_pending_actions", {})
    assert [a["id"] for a in listed["pending_actions"]] == [body["pending_action_id"]]


def test_preview_rebalance_unknown_portfolio(client, monkeypatch, tmp_path):
    monkeypatch.setattr(
        pending_actions_store, "PENDING_ACTIONS_PATH", tmp_path / "pending_actions.json"
    )
    mcp = _enable_live_tools(monkeypatch)
    body = _call(mcp, "preview_rebalance", {"portfolio_id": "nope"})
    assert "error" in body


def test_preview_rebalance_idempotency_key_dedupes(
    client, fake_ibkr_adapter, monkeypatch, tmp_path
):
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")
    monkeypatch.setattr(
        pending_actions_store, "PENDING_ACTIONS_PATH", tmp_path / "pending_actions.json"
    )
    portfolio = portfolio_store.create_portfolio(
        portfolio_store.SavedPortfolio(
            name="MCP Live Blend",
            benchmark_symbol="SPY",
            sleeves=[
                portfolio_store.SavedPortfolioSleeve(
                    name="equal_weight", code=EQUAL_WEIGHT_CODE,
                    symbols=["AAA", "BBB"], weight=1.0,
                ),
            ],
        )
    )

    mcp = _enable_live_tools(monkeypatch)
    first = _call(mcp, "preview_rebalance", {
        "portfolio_id": portfolio.id, "idempotency_key": "k",
    })
    second = _call(mcp, "preview_rebalance", {
        "portfolio_id": portfolio.id, "idempotency_key": "k",
    })
    assert first["pending_action_id"] == second["pending_action_id"]
    staged = pending_actions_store.list_pending_actions()
    assert len(staged) == 1
    assert fake_ibkr_adapter.submitted == []
