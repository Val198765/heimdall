"""Read-only MCP tools -- thin adapters over the existing API handlers, never new compute
paths or engine internals (see docs/AUDIT_PLAN.md §6.1).

Every function here returns a JSON-serializable dict (pydantic models are dumped with
`model_dump(mode="json")`), so the MCP layer is a pure pass-through. Heavy compute tools
(`run_backtest` / `run_portfolio_backtest` / `optimize_portfolio`) follow the exact job
pattern the REST API uses (`core/jobs.py` create_job/run_in_background/get_job) and return a
`job_id` immediately; the matching `*_result` tools poll it. They never block a tool call
on a long run.
"""

import base64
from datetime import date
from typing import Any
from app.api import (
    backtest as backtest_api,
    data_coverage as data_coverage_api,
    live as live_api,
    portfolio as portfolio_api,
    risk as risk_api,
    strategies as strategies_api,
    symbols as symbols_api,
    universes as universes_api,
)
from app.api.backtest import RunBacktestRequest
from app.mcp._broker_thread import run_broker_call
from app.api.portfolio import BlendRequest
from app.api.risk import OptimizeRequest
from app.api.strategies import RunStrategyRequest
from app.core import portfolio_store, settings_store, strategy_store
from app.core.jobs import create_job, get_job, run_in_background
from app.reporting.tear_sheet import render_excel, render_pdf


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


def run_saved_portfolio_backtest(
    portfolio_id: str,
    start: str,
    end: str,
    cost_model: dict | None = None,
    compare_benchmark_symbols: list[str] | None = None,
    parallel_sleeves: bool = False,
    max_gross_leverage: float | None = None,
    min_cash_pct: float = 0.0,
    whole_shares: bool = False,
    benchmark_symbol: str | None = None,
) -> dict:
    """Run a *saved* portfolio from the library in the background -- same job pattern as
    `run_portfolio_backtest`, but the sleeves come from the saved portfolio (find its id with
    `list_portfolios`). Returns `{job_id}` immediately; poll with
    `get_portfolio_backtest_result(job_id)`. `benchmark_symbol` defaults to the portfolio's
    own saved benchmark."""
    saved = next((p for p in portfolio_store.list_portfolios() if p.id == portfolio_id), None)
    if saved is None:
        return {"error": f"Portfolio {portfolio_id!r} not found."}
    request = BlendRequest(
        sleeves=[
            {
                "name": s.name,
                "code": s.code,
                "symbols": s.symbols,
                "universe_index": s.universe_index,
                "weight": s.weight,
                "enforce_membership_eligibility": s.enforce_membership_eligibility,
            }
            for s in saved.sleeves
        ],
        benchmark_symbol=benchmark_symbol or saved.benchmark_symbol,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        cost_model=cost_model,
        compare_benchmark_symbols=compare_benchmark_symbols
        or saved.compare_benchmark_symbols,
        parallel_sleeves=parallel_sleeves,
        max_gross_leverage=max_gross_leverage,
        min_cash_pct=min_cash_pct,
        whole_shares=whole_shares,
    )
    return _start_job(
        lambda progress_cb: _dump(portfolio_api._run_portfolio_backtest(request, progress_cb))
    )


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
# Compute (job-based, never blocking)
# ---------------------------------------------------------------------------

# One active MCP compute job at a time (docs/AUDIT_PLAN.md §6.3 #4): a second submit from
# MCP is refused with a clear message instead of queued silently -- the REST API's own job
# runner still caps total concurrency, this is the MCP-specific "don't stack jobs" guard.
_compute_job_lock = __import__("threading").Lock()
_active_compute_job_id: str | None = None


def _start_job(work) -> dict:
    global _active_compute_job_id
    with _compute_job_lock:
        if _active_compute_job_id is not None:
            return {"error": "a backtest/optimize job is already running -- poll it or wait."}
        job = create_job()
        _active_compute_job_id = job.id

    def release(progress_cb):
        global _active_compute_job_id
        try:
            return work(progress_cb)
        finally:
            with _compute_job_lock:
                if _active_compute_job_id == job.id:
                    _active_compute_job_id = None

    run_in_background(job, release)
    return {"job_id": job.id, "status": "running"}


def _job_status(job_id: str) -> dict:
    job = get_job(job_id)
    if job is None:
        return {"error": f"Job {job_id!r} not found (it may have expired)."}
    return {
        "status": job.status,
        "completed": job.completed,
        "total": job.total,
        "error": job.error,
        "result": job.result if job.status == "done" else None,
    }


def run_backtest(
    code: str,
    benchmark_symbol: str,
    start: str,
    end: str,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    lookback_days: int = 0,
    whole_shares: bool = False,
    min_cash_pct: float = 0.0,
    max_gross_leverage: float = 1.0,
    cost_model: dict | None = None,
    compare_benchmark_symbols: list[str] | None = None,
) -> dict:
    """Run a strategy backtest in the background. Returns `{job_id}` immediately; poll with
    `get_backtest_result(job_id)`. `code` is the strategy's `on_rebalance` Python source.
    `start`/`end` are ISO dates. `cost_model` (optional) overrides cost defaults."""
    request = RunBacktestRequest(
        code=code,
        benchmark_symbol=benchmark_symbol,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        symbols=symbols,
        universe_index=universe_index,
        lookback_days=lookback_days,
        whole_shares=whole_shares,
        min_cash_pct=min_cash_pct,
        max_gross_leverage=max_gross_leverage,
        cost_model=cost_model,
        compare_benchmark_symbols=compare_benchmark_symbols or [],
    )
    return _start_job(lambda progress_cb: _dump(backtest_api._run_backtest(request, progress_cb)))


def get_backtest_result(job_id: str) -> dict:
    """Poll a backtest job started with `run_backtest`: status, progress, and (when done) the
    full result -- metrics, series, cost totals, tear-sheet inputs."""
    return _job_status(job_id)


def run_portfolio_backtest(
    sleeves: list[dict],
    benchmark_symbol: str,
    start: str,
    end: str,
    cost_model: dict | None = None,
    compare_benchmark_symbols: list[str] | None = None,
    parallel_sleeves: bool = False,
    max_gross_leverage: float | None = None,
    min_cash_pct: float = 0.0,
    whole_shares: bool = False,
) -> dict:
    """Run a multi-sleeve portfolio backtest in the background. Returns `{job_id}` immediately;
    poll with `get_portfolio_backtest_result(job_id)`. Each sleeve dict is `{name, code,
    symbols|universe_index, weight, rebalance_frequency, ...}` (see the API's SleeveInput)."""
    request = BlendRequest(
        sleeves=sleeves,
        benchmark_symbol=benchmark_symbol,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        cost_model=cost_model,
        compare_benchmark_symbols=compare_benchmark_symbols or [],
        parallel_sleeves=parallel_sleeves,
        max_gross_leverage=max_gross_leverage,
        min_cash_pct=min_cash_pct,
        whole_shares=whole_shares,
    )
    return _start_job(
        lambda progress_cb: _dump(portfolio_api._run_portfolio_backtest(request, progress_cb))
    )


def get_portfolio_backtest_result(job_id: str) -> dict:
    """Poll a portfolio backtest job started with `run_portfolio_backtest`."""
    return _job_status(job_id)


def optimize_portfolio(
    sleeves: list[dict],
    benchmark_symbol: str,
    start: str,
    end: str,
    max_gross_leverage: float = 1.0,
    optimize_mode: str = "risk_aversion",
    risk_aversion: float = 3.0,
    target_tracking_error: float | None = None,
    target_volatility: float | None = None,
    weighting_code: str | None = None,
    cost_model: dict | None = None,
    compare_benchmark_symbols: list[str] | None = None,
    run_resampling: bool = False,
    n_resamples: int = 300,
    parallel_sleeves: bool = False,
) -> dict:
    """Solve sleeve weights for a portfolio in the background. Returns `{job_id}` immediately;
    poll with `get_optimize_result(job_id)`. `optimize_mode` is one of risk_aversion /
    risk_budget / volatility_target / min_variance / custom / treynor_black."""
    request = OptimizeRequest(
        sleeves=sleeves,
        benchmark_symbol=benchmark_symbol,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        max_gross_leverage=max_gross_leverage,
        optimize_mode=optimize_mode,
        risk_aversion=risk_aversion,
        target_tracking_error=target_tracking_error,
        target_volatility=target_volatility,
        weighting_code=weighting_code,
        cost_model=cost_model,
        compare_benchmark_symbols=compare_benchmark_symbols or [],
        run_resampling=run_resampling,
        n_resamples=n_resamples,
        parallel_sleeves=parallel_sleeves,
    )
    return _start_job(
        lambda progress_cb: _dump(risk_api._optimize_portfolio(request, progress_cb))
    )


def get_optimize_result(job_id: str) -> dict:
    """Poll an optimization job started with `optimize_portfolio`."""
    return _job_status(job_id)


def run_strategy(
    code: str,
    start: str,
    end: str,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    lookback_days: int = 0,
    enforce_membership_eligibility: bool = False,
) -> dict:
    """Run a strategy over [start, end] synchronously (fast for small universes) and return
    its per-rebalance-day weights. For a full backtest with metrics/costs use `run_backtest`."""
    request = RunStrategyRequest(
        code=code,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        symbols=symbols,
        universe_index=universe_index,
        lookback_days=lookback_days,
        enforce_membership_eligibility=enforce_membership_eligibility,
    )
    return _dump(strategies_api.run_strategy(request))


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def get_tear_sheet(
    format: str = "pdf",
    code: str = "",
    benchmark_symbol: str = "",
    start: str = "",
    end: str = "",
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    lookback_days: int = 0,
    whole_shares: bool = False,
    min_cash_pct: float = 0.0,
    max_gross_leverage: float = 1.0,
    cost_model: dict | None = None,
    compare_benchmark_symbols: list[str] | None = None,
) -> dict:
    """Build a one-page PDF (`format="pdf"`, default) or full Excel workbook
    (`format="excel"`) tear sheet for a backtest and return it as base64 (MCP cannot carry
    raw binary). Same parameters as `run_backtest`; the run is recomputed here exactly like
    the REST `/report/pdf` and `/report/excel` endpoints do (the report builder needs the raw
    engine result, which a completed job's JSON response doesn't carry). Returns
    `{"base64": ..., "media_type": ..., "filename": ...}`."""
    request = RunBacktestRequest(
        code=code,
        benchmark_symbol=benchmark_symbol,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        symbols=symbols,
        universe_index=universe_index,
        lookback_days=lookback_days,
        whole_shares=whole_shares,
        min_cash_pct=min_cash_pct,
        max_gross_leverage=max_gross_leverage,
        cost_model=cost_model,
        compare_benchmark_symbols=compare_benchmark_symbols or [],
    )
    response, result, bars_by_symbol = backtest_api._run_backtest_internal(request)
    if not response.ok or result is None:
        return {"error": response.error or "Backtest failed."}
    tear_sheet_data = backtest_api._build_tear_sheet_data(request, response, result, bars_by_symbol)
    if format == "excel":
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"heimdall-{tear_sheet_data.name}-report.xlsx".replace(" ", "-")
        content = render_excel(tear_sheet_data)
    else:  # pdf
        media_type = "application/pdf"
        filename = f"heimdall-{tear_sheet_data.name}-report.pdf".replace(" ", "-")
        content = render_pdf(tear_sheet_data)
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
    "get_settings": get_settings,
    "get_data_coverage": get_data_coverage,
    "list_universes": list_universes,
    "search_symbols": search_symbols,
    "run_backtest": run_backtest,
    "get_backtest_result": get_backtest_result,
    "run_portfolio_backtest": run_portfolio_backtest,
    "run_saved_portfolio_backtest": run_saved_portfolio_backtest,
    "get_portfolio_backtest_result": get_portfolio_backtest_result,
    "optimize_portfolio": optimize_portfolio,
    "get_optimize_result": get_optimize_result,
    "run_strategy": run_strategy,
    "get_tear_sheet": get_tear_sheet,
}

# Live reads are registered only when HEIMDALL_MCP_ENABLE_LIVE_TOOLS is set (default off) --
# they read broker state and deserve an explicit opt-in per docs/AUDIT_PLAN.md §6.3.
LIVE_READ_TOOLS: dict[str, Any] = {
    "get_live_account": get_live_account,
    "get_live_ex_ante_risk": get_live_ex_ante_risk,
    "get_live_ex_post_performance": get_live_ex_post_performance,
    "get_live_blotter": get_live_blotter,
}
