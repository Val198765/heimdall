import pytest
from fastapi.testclient import TestClient

from tests.conftest import EQUAL_WEIGHT_CODE


def test_run_backtest_returns_ok_with_series_and_metrics(client: TestClient):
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
    assert body["error"] is None
    assert len(body["series"]) > 0
    assert body["gross_metrics"] is not None
    assert body["net_metrics"] is not None
    # New deeper ex-post metrics should be present in the response schema.
    assert "sortino" in body["gross_metrics"]
    assert "jensens_alpha" in body["gross_metrics"]
    assert body["diagnostics"]["empty_weight_days"] == 0
    assert body["diagnostics"]["effective_lookback_days"] == 0
    assert body["diagnostics"]["elapsed_seconds"] >= 0
    # Liquidity and factor-correlation fields are always present (possibly empty), even without
    # a synced classification cache or real factor-proxy data in the fake feed.
    assert "liquidity" in body
    assert "factor_correlations" in body
    assert "sector_exposure_over_time" in body


def test_tax_model_settings_default_applies_only_under_whole_shares(client: TestClient):
    """Regression test for the settings_store.py wiring gap: turning on tax_enabled via
    Settings should populate tax_summary on a whole_shares=True run that omits tax_model
    entirely, but must NOT make an ordinary continuous-weight run start failing."""
    settings = client.get("/api/settings").json()
    settings["tax_enabled"] = True
    settings["tax_short_term_rate"] = 0.30
    resp = client.put("/api/settings", json=settings)
    assert resp.status_code == 200

    whole_shares_resp = client.post(
        "/api/backtest/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "BBB",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "whole_shares": True,
        },
    )
    body = whole_shares_resp.json()
    assert body["ok"] is True
    assert body["tax_summary"] is not None

    continuous_resp = client.post(
        "/api/backtest/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "BBB",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    continuous_body = continuous_resp.json()
    assert continuous_body["ok"] is True
    assert continuous_body["error"] is None
    assert continuous_body["tax_summary"] is None


def test_run_backtest_returns_exposure_scaled_net_metrics(client: TestClient):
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
    assert body["exposure_scaled_net_metrics"] is not None
    assert "active_return_annualized" in body["exposure_scaled_net_metrics"]
    # Fully long, no leverage -- net exposure is 1.0x every day, so the exposure-scaled
    # benchmark should be identical to the plain benchmark, and both metrics sets should match.
    assert body["exposure_scaled_net_metrics"]["active_return_annualized"] == pytest.approx(
        body["net_metrics"]["active_return_annualized"], rel=1e-9
    )


DOLLAR_NEUTRAL_CODE = """
def on_rebalance(snapshot):
    # Long AAA (trending) / short ZZZ (seeded random walk) -- net exposure 0.5 - 0.5 == 0
    # every day, but the book's *returns* still have real variance (unlike shorting the flat
    # BBB, which would make the whole book's return series constant and every regression-based
    # metric undefined regardless of benchmark).
    return {"AAA": 0.5, "ZZZ": -0.5}
"""


def test_run_backtest_exposure_scaled_metrics_near_zero_for_dollar_neutral_strategy(client: TestClient):
    # Benchmark against ZZZ (seeded random walk, real return variance) rather than AAA/SPY
    # (constant-return series in FakeFeed: AAA grows at exactly 1.005/day, so its *returns*
    # are all 0.005 and any regression against it is degenerate no matter the book).
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": DOLLAR_NEUTRAL_CODE,
            "symbols": ["AAA", "ZZZ"],
            "benchmark_symbol": "ZZZ",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    # Net exposure is 0.5 - 0.5 == 0 every day -- the exposure-scaled benchmark is a flat zero
    # series (no variance), so beta/alpha against it are undefined (nan), same convention as
    # jensens_alpha_beta against any other constant benchmark -- unlike net_metrics, which
    # (unfairly, for a dollar-neutral book) regresses the same returns against the real,
    # varying ZZZ benchmark.
    assert body["exposure_scaled_net_metrics"]["beta"] is None
    assert body["net_metrics"]["beta"] is not None


def test_run_backtest_whole_shares_tax_mode_still_prices_the_short_leg(client: TestClient):
    """Regression test: docs/ENGINE_ISSUES.md's "Gap A"/"Gap B" once described whole_shares=True
    + tax_model.enabled runs as blind to an L/S strategy's short leg (short_borrow/short_mv
    forced to 0, short positions never lot-tracked). `engine/share_accounting.py::run_share_based`
    and `engine/tax_lots.py::TaxLotTracker` both split/track long and short separately today --
    this locks that in so it can't silently regress back to the old combined-leverage behavior."""
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": DOLLAR_NEUTRAL_CODE,
            "symbols": ["AAA", "ZZZ"],
            "benchmark_symbol": "ZZZ",
            "start": "2024-01-01",
            "end": "2024-03-15",
            "whole_shares": True,
            "tax_model": {"enabled": True},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    # The short leg still costs real borrow fees...
    assert body["cost_totals"]["total_short_borrow"] > 0
    # ...and its realized P&L reaches the tax summary (not just the long leg's).
    assert body["tax_summary"]["realized_short_term_gain"] != 0.0


SHORT_ONLY_CODE = """
def on_rebalance(snapshot):
    return {"AAA": -0.5, "BBB": -0.5}
"""


def test_run_backtest_per_security_short_borrow_override_increases_cost(client: TestClient):
    def run(overrides):
        return client.post(
            "/api/backtest/run",
            json={
                "code": SHORT_ONLY_CODE,
                "symbols": ["AAA", "BBB"],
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


def test_run_backtest_liquidity_reports_days_to_liquidate_per_symbol(client: TestClient):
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
    body = resp.json()
    assert body["ok"] is True
    symbols = {p["symbol"] for p in body["liquidity"]}
    assert symbols == {"AAA", "BBB"}
    for point in body["liquidity"]:
        # FakeFeed always returns a positive volume/close, so this should resolve to a real
        # number, not None.
        assert point["days_to_liquidate"] is not None
        assert point["days_to_liquidate"] > 0


def test_run_backtest_factor_correlations_skip_unavailable_proxies_gracefully(client: TestClient):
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
    body = resp.json()
    assert body["ok"] is True
    # FakeFeed serves *something* for any symbol (flat/trend), so every proxy resolves rather
    # than being skipped -- the important thing is this doesn't error out.
    assert isinstance(body["factor_correlations"], list)


def test_run_backtest_rejects_both_symbols_and_universe_index(client: TestClient):
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA"],
            "universe_index": "TEST_INDEX",
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 422


def test_run_backtest_surfaces_strategy_error_as_ok_false(client: TestClient):
    bad_code = """
def on_rebalance(snapshot):
    raise ValueError("boom")
"""
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": bad_code,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "boom" in body["error"]


def test_run_backtest_with_universe_index(client: TestClient):
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "universe_index": "TEST_INDEX",
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    # FakeFeed has no get_constituents_frame/sector map -- degrades to empty, not an error.
    assert body["sector_attribution"] == {}


def test_run_backtest_lookback_days_avoids_empty_weights_error(client: TestClient):
    lookback_code = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if any(len(snapshot.bars[s]) < 15 for s in symbols):
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""
    # Short window, strategy needs 15 days of history -> fails without a lookback buffer.
    short = client.post(
        "/api/backtest/run",
        json={
            "code": lookback_code,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-01-15",
        },
    )
    assert short.json()["ok"] is False

    buffered = client.post(
        "/api/backtest/run",
        json={
            "code": lookback_code,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-01-15",
            "lookback_days": 30,
        },
    )
    assert buffered.json()["ok"] is True


def test_run_backtest_trims_leading_warmup_shortfall_days(client: TestClient):
    lookback_code = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if any(len(snapshot.bars[s]) < 15 for s in symbols):
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""
    # `lookback_days=5` isn't enough to cover the strategy's own 15-bar need on day one, so the
    # first several rebalance days return empty weights before the strategy has enough history --
    # this should be trimmed off the front of the series/diagnostics rather than baked in as a
    # flat prefix.
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": lookback_code,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "lookback_days": 5,
        },
    )
    body = resp.json()
    assert body["ok"] is True
    diag = body["diagnostics"]
    assert diag["first_active_date"] is not None
    assert diag["first_active_date"] > "2024-01-01"
    assert len(body["series"]) > 0
    # The reported series starts at or after the trimmed signal date (execution lags signal by
    # two trading days per the engine's timing model), never at the original requested `start`.
    assert body["series"][0]["date"] >= diag["first_active_date"]
    assert body["series"][0]["date"] > "2024-01-01"


def test_run_backtest_uses_code_declared_warmup_days_automatically(client: TestClient):
    warmup_code = """
WARMUP_DAYS = 30

def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if any(len(snapshot.bars[s]) < 15 for s in symbols):
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": warmup_code,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-01-15",
        },
    )
    body = resp.json()
    assert body["ok"] is True
    assert body["diagnostics"]["effective_lookback_days"] == 30


def test_run_backtest_report_pdf_returns_pdf_bytes(client: TestClient):
    resp = client.post(
        "/api/backtest/run/report/pdf",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content[:5] == b"%PDF-"
    assert len(resp.content) > 500


def test_run_backtest_report_excel_returns_expected_sheets(client: TestClient):
    resp = client.post(
        "/api/backtest/run/report/excel",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    assert (
        resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    import io

    import pandas as pd

    sheets = pd.read_excel(io.BytesIO(resp.content), sheet_name=None)
    assert "Run_Parameters" in sheets
    assert "ExPost_Analytics" in sheets
    assert "Daily_Series" in sheets
    assert "Historical_Asset_Weights" in sheets


def test_run_backtest_report_pdf_returns_400_on_strategy_error(client: TestClient):
    bad_code = """
def on_rebalance(snapshot):
    raise ValueError("boom")
"""
    resp = client.post(
        "/api/backtest/run/report/pdf",
        json={
            "code": bad_code,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 400


def test_run_backtest_compares_against_additional_benchmarks(client: TestClient):
    resp = client.post(
        "/api/backtest/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-02-15",
            "compare_benchmark_symbols": ["BBB", "AAA"],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    symbols = {c["symbol"] for c in body["additional_benchmarks"]}
    assert symbols == {"AAA", "BBB"}
    for comparison in body["additional_benchmarks"]:
        assert len(comparison["series"]) > 0
        assert "sortino" in comparison["metrics"]


_PICK_ONE_CODE = """
PARAMS = {"WEIGHT_ON": 0}
PARAM_GRID = {"WEIGHT_ON": [0, 1]}

def on_rebalance(snapshot):
    symbols = ["AAA", "BBB"]
    chosen = symbols[PARAMS["WEIGHT_ON"]]
    return {chosen: 1.0}
"""


def test_param_walk_forward_requires_a_declared_param_grid(client: TestClient):
    resp = client.post(
        "/api/backtest/param-walk-forward",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-06-01",
            "train_window_days": 20,
            "test_window_days": 10,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "PARAM_GRID" in body["error"]


def test_param_walk_forward_picks_the_appreciating_symbol_every_window(client: TestClient):
    resp = client.post(
        "/api/backtest/param-walk-forward",
        json={
            "code": _PICK_ONE_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-06-01",
            "train_window_days": 20,
            "test_window_days": 10,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["param_grid"] == {"WEIGHT_ON": [0, 1]}
    assert len(body["segments"]) > 0
    for seg in body["segments"]:
        assert seg["params"] == {"WEIGHT_ON": 0}
    assert len(body["series"]) > 0
    assert body["out_of_sample_metrics"] is not None


def test_param_walk_forward_start_and_poll_job(client: TestClient):
    resp = client.post(
        "/api/backtest/param-walk-forward/start",
        json={
            "code": _PICK_ONE_CODE,
            "symbols": ["AAA", "BBB"],
            "benchmark_symbol": "SPY",
            "start": "2024-01-01",
            "end": "2024-06-01",
            "train_window_days": 20,
            "test_window_days": 10,
        },
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]

    for _ in range(50):
        status_resp = client.get(f"/api/backtest/param-walk-forward/{job_id}")
        assert status_resp.status_code == 200
        status = status_resp.json()
        if status["status"] != "running":
            break
    assert status["status"] == "done"
    assert status["result"]["ok"] is True
