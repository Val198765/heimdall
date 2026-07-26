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
