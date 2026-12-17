"""Per-strategy code overrides (STRATEGY_SETTINGS / top-level constants) + examples."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.accounting.service import (
    AccountingBacktestRequestData,
    MultiSleeveRequestData,
    SleeveRequestData,
)
from app.core.settings_store import EngineSettings
from app.core.strategy_overrides import StrategySettingsError, parse_strategy_overrides


def test_parse_strategy_settings_dict_and_aliases():
    code = '''
STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.7,
    "min_cash": 0.05,
    "margin_spread": 0.02,
    "initial_capital": 250000,
    "slippage_bps": 8,
    "rebalance_frequency": "monthly",
    "warmup_days": 90,
}

def on_rebalance(snapshot):
    return {}
'''
    ov = parse_strategy_overrides(code)
    assert ov.settings["max_gross_leverage"] == 1.7
    assert ov.settings["min_cash_pct"] == 0.05
    assert ov.settings["financing_spread"] == 0.02
    assert ov.settings["aum"] == 250000
    assert ov.settings["slippage_bps"] == 8
    assert ov.settings["rebalance_frequency"] == "monthly"
    assert ov.warmup_days == 90
    assert ov.rebalance_frequency == "monthly"


def test_parse_top_level_constants_and_invalid_keys():
    code = '''
MAX_GROSS_LEVERAGE = 1.4
MIN_CASH_PCT = 0.1
REBALANCE_FREQUENCY = "weekly"
WARMUP_DAYS = 120

def on_rebalance(snapshot):
    return {}
'''
    ov = parse_strategy_overrides(code)
    assert ov.settings["max_gross_leverage"] == 1.4
    assert ov.settings["min_cash_pct"] == 0.1
    assert ov.settings["rebalance_frequency"] == "weekly"
    assert ov.rebalance_frequency == "weekly"
    assert ov.warmup_days == 120

    with pytest.raises(StrategySettingsError):
        parse_strategy_overrides('STRATEGY_SETTINGS = {"not_a_real_setting": 1}')
    with pytest.raises(StrategySettingsError):
        parse_strategy_overrides('STRATEGY_SETTINGS = {"rebalance_frequency": "hourly"}')
    with pytest.raises(StrategySettingsError):
        parse_strategy_overrides('STRATEGY_SETTINGS = "not a dict"')


def test_from_settings_applies_overrides_without_mutating_global_settings():
    settings = EngineSettings(
        base_currency="CAD", aum=1_000_000, max_gross_leverage=1.0, min_cash_pct=0.0,
        slippage_bps=5.0, rebalance_frequency="daily",
    )
    before = settings.model_dump()
    code = '''
STRATEGY_SETTINGS = {
    "max_gross_leverage": 2.0,
    "min_cash_pct": 0.05,
    "slippage_bps": 12,
    "rebalance_frequency": "monthly",
    "warmup_days": 200,
}

def on_rebalance(snapshot):
    return {}
'''
    req = AccountingBacktestRequestData.from_settings(
        settings, code=code, symbols=["RY.ca"], start=date(2025, 1, 2), end=date(2025, 6, 30),
    )
    assert req.max_gross_leverage == 2.0
    assert req.min_cash_pct == 0.05
    assert req.execution.slippage_bps == 12
    assert req.rebalance_frequency == "monthly"
    assert req.lookback_days == 200
    assert req.applied_strategy_settings["max_gross_leverage"] == 2.0
    # Global settings object untouched.
    assert settings.model_dump() == before


def test_single_sleeve_portfolio_honours_code_overrides():
    settings = EngineSettings(base_currency="CAD", aum=100_000, max_gross_leverage=1.0)
    code = '''
STRATEGY_SETTINGS = {"max_gross_leverage": 1.8, "min_cash_pct": 0.1}
def on_rebalance(snapshot):
    return {}
'''
    req = MultiSleeveRequestData.from_settings(
        settings,
        sleeves=[SleeveRequestData(name="A", code=code, symbols=["RY.ca"], weight=1.0)],
        start=date(2025, 1, 2), end=date(2025, 2, 1),
    )
    assert req.max_gross_leverage == 1.8
    assert req.min_cash_pct == 0.1
    assert settings.max_gross_leverage == 1.0
    assert "A" in req.applied_sleeve_overrides


def test_example_strategies_are_normal_library_entries(client: TestClient, tmp_path, monkeypatch):
    import json as _json
    from app.core import strategy_examples, strategy_store

    seeded = tmp_path / "strategies.json"
    seeded.write_text(_json.dumps([
        {"id": ex["id"], "name": ex["name"], "code": ex["code"],
         "symbols": ex.get("symbols"), "universe_index": ex.get("universe_index")}
        for ex in strategy_examples.STRATEGY_EXAMPLES
    ]))
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", seeded)
    resp = client.get("/api/strategy-library")
    assert resp.status_code == 200
    strategies = resp.json()
    assert len(strategies) >= 8
    assert any(s["name"] == "Long/Short Low Volatility (Dollar-Neutral)" for s in strategies)
    assert any(s["name"].startswith("ES Futures Trend") for s in strategies)
    cash_parking = next(s for s in strategies if s["name"] == "Cash Parking / Sweep Demo")
    assert cash_parking["universe_index"] == "S&P TSX 60"
    assert cash_parking["symbols"] is None
    # No separate examples endpoint/silo in the API.
    assert client.get("/api/strategy-library/examples").status_code == 405 or client.get("/api/strategy-library/examples").status_code == 404
