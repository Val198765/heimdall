"""Read-only MCP tools -- thin adapters over the active API handlers, never new compute
paths or engine internals.

Every function here returns a JSON-serializable dict (pydantic models are dumped with
`model_dump(mode="json")`), so the MCP layer is a pure pass-through. Heavy accounting runs use
the authoritative ledger-backed engine.
"""

import base64
from datetime import date
from typing import Any
from app.accounting import (
    reporting as accounting_reporting,
    run_store,
    service as accounting_service,
)
from app.accounting.attribution import build_pnl_attribution_from_serialized
from app.accounting.service import AccountingBacktestRequestData
from app.api import (
    accounting as accounting_api,
    data_coverage as data_coverage_api,
    live as live_api,
    symbols as symbols_api,
    universes as universes_api,
)
from app.api.accounting import AccountingBacktestRequest
from app.mcp._broker_thread import run_broker_call
from app.core import ml_model_store, portfolio_store, project_store, settings_store, strategy_store
from app.core.safe_errors import safe_error_message


def _dump(model) -> dict:
    """pydantic -> plain dict for the MCP JSON layer."""
    return model.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Library / settings reads
# ---------------------------------------------------------------------------


def list_strategies() -> dict:
    """Every saved strategy in the library (name, code, universe source), as
    `{"strategies": [...]}` -- a single JSON array, since FastMCP splits bare-list returns
    into one content block per element."""
    return {"strategies": [_dump(s) for s in strategy_store.list_strategies()]}


def get_strategy(strategy_id: str) -> dict:
    """One saved strategy by id; `{"error": ...}` if not found."""
    for s in strategy_store.list_strategies():
        if s.id == strategy_id:
            return _dump(s)
    return {"error": f"Strategy {strategy_id!r} not found."}


def list_portfolios() -> dict:
    """Every saved portfolio (sleeves, weights, benchmark), as `{"portfolios": [...]}` -- a
    single JSON array (see `list_strategies` for why)."""
    return {"portfolios": [_dump(p) for p in portfolio_store.list_portfolios()]}


def get_portfolio(portfolio_id: str) -> dict:
    """One saved portfolio by id; `{"error": ...}` if not found."""
    for p in portfolio_store.list_portfolios():
        if p.id == portfolio_id:
            return _dump(p)
    return {"error": f"Portfolio {portfolio_id!r} not found."}


def list_projects() -> dict:
    """Every saved project workspace (lifecycle status, locked Train/Validation/OOS splits,
    linked notebooks/strategies/portfolios, OOS/deployment state), as `{"projects": [...]}`."""
    return {"projects": [_dump(p) for p in project_store.list_projects()]}


def get_project(project_id: str) -> dict:
    """One project by id; `{"error": ...}` if not found."""
    project = project_store.get_project(project_id)
    if project is None:
        return {"error": f"Project {project_id!r} not found."}
    return _dump(project)


def list_ml_models() -> dict:
    """Every saved ML model artifact summary (id, name, model type, feature spec, metrics),
    as `{"models": [...]}`; raw coefficient arrays are omitted from the list view."""
    return {"models": [record.summary() for record in ml_model_store.list_ml_models()]}


def get_ml_model(identifier: str) -> dict:
    """One saved ML model artifact by id or name (including serialized state);
    `{"error": ...}` if not found."""
    record = ml_model_store.get_ml_model(identifier)
    if record is None:
        return {"error": f"ML model artifact {identifier!r} not found."}
    return _dump(record)


def get_settings() -> dict:
    """Current global engine settings (cost model defaults, margin mode, risk-free rate)."""
    return _dump(settings_store.load_settings())


def get_data_coverage() -> dict:
    """What price/membership/classification data is cached and its date range."""
    return _dump(data_coverage_api.get_data_coverage())


def list_universes() -> dict:
    """Known universes (index names) with whether each is cached locally."""
    return _dump(universes_api.list_universes())


def search_symbols(q: str = "", limit: int = 20) -> dict:
    """Case-insensitive prefix search over the cached symbol universe."""
    return _dump(symbols_api.list_symbols(q=q, limit=limit))


# ---------------------------------------------------------------------------
# Accounting engine (authoritative ledger-backed backtest path)
# ---------------------------------------------------------------------------

_ACCOUNTING_DIAGNOSTIC_KEYS = (
    "strategy_runner",
    "benchmark",
    "benchmark_error",
    "policy_rate_symbols_used",
    "policy_rate_symbols_missing",
    "fx_symbols_used",
    "strategy_settings_overrides",
    "futures_rolls",
    "run_save_error",
)

_NO_ACCOUNTING_RUN = "No accounting run found yet. Run run_accounting_backtest first."
_ORIGINAL_ACCOUNTING_RUN = accounting_service.run_accounting_backtest


def _accounting_run_fn():
    """Resolve the accounting backtest runner, honoring a test/plugin monkeypatch on either
    the service module or the API module that re-exports it."""
    service_fn = accounting_service.run_accounting_backtest
    api_fn = accounting_api.run_accounting_backtest
    if service_fn is not _ORIGINAL_ACCOUNTING_RUN:
        return service_fn
    if api_fn is not _ORIGINAL_ACCOUNTING_RUN:
        return api_fn
    return service_fn


def _accounting_tool_error(error_code: str, message: str) -> dict:
    """Consistent unsuccessful shape for `run_accounting_backtest`."""
    return {
        "ok": False,
        "error": message,
        "error_code": error_code,
        "run_id": None,
        "summary": {},
        "benchmark": None,
        "diagnostics": {},
        "fills_count": 0,
        "rejected_count": 0,
        "events_count": 0,
    }


def _accounting_benchmark_summary(benchmark: dict | None) -> dict | None:
    """Trim the benchmark payload to metadata + metrics (no nav/returns series)."""
    if not benchmark:
        return None
    return {
        "symbol": benchmark.get("symbol"),
        "name": benchmark.get("name"),
        "kind": benchmark.get("kind"),
        "metrics": benchmark.get("metrics") or {},
        "comparison": benchmark.get("comparison") or {},
    }


def run_accounting_backtest(
    code: str,
    start: str,
    end: str,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    lookback_days: int = 0,
    rebalance_frequency: str | None = None,
    name: str | None = None,
    project_id: str | None = None,
    split_stage: str | None = None,
) -> dict:
    """Run the authoritative ledger-backed accounting backtest synchronously and persist it
    as the latest run (replacing any previous run artifacts). `start`/`end` are ISO dates.
    Provide exactly one of `symbols` or `universe_index`. Optional `project_id` +
    `split_stage` (`train`/`validation`/`oos`) validates the project split window and enforces
    OOS locking (OOS data is blocked while building and OOS runs are one-time only). Returns
    `{ok, run_id, summary, benchmark, diagnostics, fills_count, rejected_count, events_count}`
    (plus `error` / `error_code` on failure). No orders are placed."""
    try:
        start_date = date.fromisoformat(start)
        end_date = date.fromisoformat(end)
    except (TypeError, ValueError):
        return _accounting_tool_error(
            "invalid_date", "`start` and `end` must be ISO dates (YYYY-MM-DD)."
        )

    has_symbols = bool(symbols)
    has_universe = bool(universe_index)
    if has_symbols == has_universe:
        if has_symbols:
            return _accounting_tool_error(
                "universe_source_conflict",
                "Provide exactly one of `symbols` or `universe_index` (both were given).",
            )
        return _accounting_tool_error(
            "universe_source_missing",
            "Provide exactly one of `symbols` or `universe_index` (neither was given).",
        )
    if start_date >= end_date:
        return _accounting_tool_error("invalid_date_range", "`start` must be before `end`.")
    if lookback_days < 0 or lookback_days > 3650:
        return _accounting_tool_error(
            "invalid_lookback", "`lookback_days` must be between 0 and 3650."
        )
    if rebalance_frequency not in (None, "daily", "weekly", "monthly"):
        return _accounting_tool_error(
            "invalid_rebalance_frequency",
            "`rebalance_frequency` must be daily, weekly or monthly.",
        )

    try:
        request = AccountingBacktestRequest(
            name=name,
            code=code,
            symbols=symbols,
            universe_index=universe_index,
            start=start_date,
            end=end_date,
            lookback_days=lookback_days,
            rebalance_frequency=rebalance_frequency,
            project_id=project_id,
            split_stage=split_stage,
        )
        stage_error = accounting_api._research_request_error(request)
        if stage_error:
            return _accounting_tool_error("project_workflow_blocked", stage_error)
        data = AccountingBacktestRequestData.from_settings(
            settings_store.load_settings(),
            code=request.code,
            symbols=request.symbols,
            universe_index=request.universe_index,
            start=request.start,
            end=request.end,
            lookback_days=request.lookback_days,
            rebalance_frequency=request.rebalance_frequency,
        )
        result = _accounting_run_fn()(data)
        payload = accounting_api._finalize_run(
            result,
            kind="backtest",
            request=request,
            request_dict=request.model_dump(mode="json"),
        )
    except Exception as exc:  # noqa: BLE001 - surface errors cleanly like the REST route
        return _accounting_tool_error(
            "run_failed", safe_error_message(exc, "accounting_backtest")
        )

    payload_dict = payload.model_dump(mode="json")
    if not payload.ok:
        return _accounting_tool_error(
            "run_failed", payload.error or "Accounting backtest failed."
        )
    raw_diagnostics = payload_dict.get("diagnostics") or {}
    diagnostics = {
        key: raw_diagnostics[key]
        for key in _ACCOUNTING_DIAGNOSTIC_KEYS
        if key in raw_diagnostics
    }
    return {
        "ok": True,
        "run_id": payload.run_id,
        "summary": payload_dict.get("summary") or {},
        "benchmark": _accounting_benchmark_summary(payload_dict.get("benchmark")),
        "diagnostics": diagnostics,
        "fills_count": len(getattr(result, "fills", None) or []),
        "rejected_count": len(getattr(result, "rejected", None) or []),
        "events_count": len(getattr(result, "events", None) or []),
    }


def get_latest_accounting_run() -> dict:
    """Metadata + summary + trimmed result summary for the latest stored accounting run."""
    run = run_store.get_latest_run()
    if run is None:
        return {"error": _NO_ACCOUNTING_RUN}
    summary = run.get("summary") or {}
    result = run.get("result") or {}
    benchmark = _accounting_benchmark_summary(result.get("benchmark"))
    existing_pnl = result.get("pnl_attribution")
    if not isinstance(existing_pnl, dict) or "assets" not in existing_pnl:
        existing_pnl = build_pnl_attribution_from_serialized(result, summary=summary)
    pnl_attribution = existing_pnl
    return {
        "run_id": run.get("run_id"),
        "created_at": run.get("created_at"),
        "kind": run.get("kind"),
        "name": run.get("name"),
        "base_currency": run.get("base_currency"),
        "summary": summary,
        "diagnostics": run.get("diagnostics") or {},
        "request": run.get("request") or {},
        "settings": run.get("settings") or {},
        "benchmark": benchmark,
        "result": {
            "summary": result.get("summary") or summary,
            "benchmark": benchmark,
            "cost_totals": result.get("cost_totals") or {},
            "trial_balance": result.get("trial_balance") or {},
            "accounting_identity": result.get("accounting_identity") or {},
            "pnl_attribution": pnl_attribution,
            "diagnostics": result.get("diagnostics") or {},
            "fills_count": len(result.get("fills") or []),
            "rejected_count": len(result.get("rejected") or []),
            "events_count": len(result.get("events") or []),
        },
    }


def get_accounting_holdings(date: str | None = None) -> dict:
    """Latest run's daily holdings, cash and margin snapshot for `date` (defaults to the
    latest date in the run)."""
    run_id = run_store.latest_run_id()
    if run_id is None:
        return {"error": _NO_ACCOUNTING_RUN}
    return {"run_id": run_id, **run_store.get_holdings(run_id, date)}


def get_accounting_ledger(
    date_from: str | None = None,
    date_to: str | None = None,
    account: str | None = None,
    page: int = 1,
    page_size: int = 100,
) -> dict:
    """Paginated ledger entries/postings for the latest accounting run, optionally filtered by
    date range and account prefix."""
    run_id = run_store.latest_run_id()
    if run_id is None:
        return {"error": _NO_ACCOUNTING_RUN}
    return {
        "run_id": run_id,
        **run_store.get_ledger(
            run_id,
            date_from=date_from,
            date_to=date_to,
            account=account,
            page=page,
            page_size=page_size,
        ),
    }


def get_accounting_events() -> dict:
    """Ledger/event timeline for the latest accounting run."""
    run_id = run_store.latest_run_id()
    if run_id is None:
        return {"error": _NO_ACCOUNTING_RUN}
    return {"run_id": run_id, "events": run_store.get_events(run_id)}


def export_accounting_fact_sheet(format: str = "pdf", template: str = "board_review") -> dict:
    """Export the latest accounting run as a base64 payload: `pdf` (board review, IC pack or
    one-page fact sheet), `csv` (zipped CSV bundle), or `excel` (xlsx workbook). For PDF,
    `template` is `board_review` (default), `ic_pack` or `fact_sheet`. Returns
    `{base64, media_type, filename}`."""
    fmt = (format or "pdf").lower()
    if fmt not in ("pdf", "csv", "excel"):
        return {"error": "`format` must be one of: pdf, csv, excel."}
    run_id = run_store.latest_run_id()
    if run_id is None:
        return {"error": _NO_ACCOUNTING_RUN}
    try:
        if fmt == "csv":
            content = accounting_reporting.export_csv_zip(run_id)
            media_type = "application/zip"
            filename = f"heimdall_{run_id}.zip"
        elif fmt == "excel":
            content = accounting_reporting.export_excel(run_id)
            media_type = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            filename = f"heimdall_{run_id}.xlsx"
        else:
            pdf_template = (template or "board_review").lower()
            if pdf_template not in ("board_review", "ic_pack", "fact_sheet"):
                return {"error": "`template` must be one of: board_review, ic_pack, fact_sheet."}
            content = accounting_reporting.export_pdf(run_id, template=pdf_template)
            media_type = "application/pdf"
            filename = (
                f"heimdall_{run_id}_ic_pack.pdf"
                if pdf_template == "ic_pack"
                else f"heimdall_{run_id}_factsheet.pdf"
            )
    except KeyError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - export failures should answer cleanly
        return {"error": safe_error_message(exc, "export_accounting_fact_sheet")}
    return {
        "base64": base64.b64encode(content).decode("ascii"),
        "media_type": media_type,
        "filename": filename,
    }


# ---------------------------------------------------------------------------
# Live reads (broker/positions -- read-only, no orders)
# ---------------------------------------------------------------------------


def get_live_account() -> dict:
    """Current live/paper account snapshot (positions, NAV, buying power) -- read-only."""
    return _dump(run_broker_call(live_api.get_account))


def get_live_ex_ante_risk(portfolio_id: str) -> dict:
    """Ex-ante risk for a live portfolio (exposure vs. its benchmark) -- no broker call."""
    return _dump(live_api.get_ex_ante_risk(portfolio_id))


def get_live_ex_post_performance(benchmark_symbol: str = "SPY") -> dict:
    """Realized account performance since NAV history started -- no broker call."""
    return _dump(live_api.get_ex_post_performance(benchmark_symbol=benchmark_symbol))


def get_live_blotter(limit: int = 100) -> dict:
    """Recently submitted live rebalances (audit trail, most recent first) -- no broker call."""
    return _dump(live_api.get_blotter(limit=limit))


# ---------------------------------------------------------------------------
# Tool registry (exposed to server.py for registration)
# ---------------------------------------------------------------------------

READ_TOOLS: dict[str, Any] = {
    "list_strategies": list_strategies,
    "get_strategy": get_strategy,
    "list_portfolios": list_portfolios,
    "get_portfolio": get_portfolio,
    "list_projects": list_projects,
    "get_project": get_project,
    "list_ml_models": list_ml_models,
    "get_ml_model": get_ml_model,
    "get_settings": get_settings,
    "get_data_coverage": get_data_coverage,
    "list_universes": list_universes,
    "search_symbols": search_symbols,
    "run_accounting_backtest": run_accounting_backtest,
    "get_latest_accounting_run": get_latest_accounting_run,
    "get_accounting_holdings": get_accounting_holdings,
    "get_accounting_ledger": get_accounting_ledger,
    "get_accounting_events": get_accounting_events,
    "export_accounting_fact_sheet": export_accounting_fact_sheet,
}

# Live reads are registered only when HEIMDALL_MCP_ENABLE_LIVE_TOOLS is set (default off) --
# they read broker state and deserve an explicit opt-in per docs/AUDIT_PLAN.md §6.3.
LIVE_READ_TOOLS: dict[str, Any] = {
    "get_live_account": get_live_account,
    "get_live_ex_ante_risk": get_live_ex_ante_risk,
    "get_live_ex_post_performance": get_live_ex_post_performance,
    "get_live_blotter": get_live_blotter,
}
