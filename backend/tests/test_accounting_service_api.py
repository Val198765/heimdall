"""Service + API tests for the ledger-backed accounting backtest path (fake in-memory source)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd

from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import AssetClass, Instrument
from app.accounting.service import (
    AccountingBacktestRequestData,
    membership_lookup_from_map,
    run_accounting_backtest,
)
from app.accounting.simulator import AccountingBacktestEngine, SimulationConfig
from app.api.accounting import AccountingBacktestRequest, _serialize_result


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
        return {d.date(): {s} for d, s in zip(self.days, [{"AAA", "BBB"}] * len(self.days))}

    def load_fx_series(self, pairs, start, end):
        return {}

    def fetch_bars(self, symbol, start, end):
        return _frame(self.days, [1.0] * len(self.days))


CODE = """
def on_rebalance(snapshot):
    return {"AAA": 0.5, "BBB": 0.5}
"""


def test_service_runs_strategy_code_through_accounting_engine():
    days = list(pd.bdate_range("2025-01-02", periods=5))
    req = AccountingBacktestRequestData(
        code=CODE,
        symbols=["AAA", "BBB"],
        start=days[0].date(),
        end=days[-1].date(),
        base_currency="USD",
        initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = run_accounting_backtest(req, source=FakeSource(days))
    assert len(result.nav) == len(days)
    assert len(result.fills) > 0
    assert result.final_trial_balance["balanced"] is True
    assert "strategy_runner" in result.diagnostics
    # NAV should be positive and change with prices.
    assert result.nav.iloc[-1] != result.nav.iloc[0]


def test_service_uses_point_in_time_index_membership_filter():
    days = list(pd.bdate_range("2025-01-02", periods=5))

    class PartialSource(FakeSource):
        def index_roster(self, index_name):
            return ["AAA", "BBB"]

        def load_index_membership(self, index_name, symbols, start, end):
            return {
                days[0].date(): {"AAA", "BBB"},
                days[1].date(): {"AAA"},
                days[2].date(): {"AAA"},
                days[3].date(): {"AAA"},
                days[4].date(): {"AAA"},
            }

    req = AccountingBacktestRequestData(
        code="""
def on_rebalance(snapshot):
    return {"AAA": 0.4, "BBB": 0.4}
""",
        universe_index="Synthetic Index",
        start=days[0].date(),
        end=days[-1].date(),
        initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = run_accounting_backtest(req, source=PartialSource(days))
    # On execution day 1, BBB is no longer a member, so no BBB buy should fill.
    assert all(f.symbol != "BBB" for f in result.fills)


def test_membership_lookup_uses_latest_known_date():
    lookup = membership_lookup_from_map(
        {date(2025, 1, 2): {"AAA"}, date(2025, 1, 6): {"BBB"}}
    )
    assert lookup("AAA", date(2025, 1, 2)) is True
    assert lookup("AAA", date(2025, 1, 3)) is True  # weekend carries latest membership
    assert lookup("AAA", date(2025, 1, 6)) is False
    assert lookup("BBB", date(2025, 1, 6)) is True
    assert lookup("AAA", date(2024, 12, 31)) is False


def test_api_request_model_serializes_result():
    days = list(pd.bdate_range("2025-01-02", periods=4))
    bars = {"AAA": _frame(days, [10.0] * 4)}
    result = AccountingBacktestEngine(
        SimulationConfig(initial_capital=100_000)
    ).run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": Instrument("AAA", AssetClass.EQUITY, "USD")},
    )
    payload = _serialize_result(result)
    assert payload.ok is True
    assert payload.trial_balance["balanced"] is True
    assert 0 < len(payload.nav) == 4
    assert payload.accounting_identity["accounting_identity_error"] == 0 or abs(
        payload.accounting_identity["accounting_identity_error"]
    ) < 1e-3


def test_api_request_validation():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AccountingBacktestRequest(
            code="x", symbols=["A"], universe_index="Dow", start=date(2025, 1, 2),
            end=date(2025, 1, 3),
        )
    with pytest.raises(ValidationError):
        AccountingBacktestRequest(
            code="x", symbols=["A"], start=date(2025, 1, 3), end=date(2025, 1, 2),
        )


def test_accounting_routes_registered_in_app(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    monkeypatch.setattr(
        "app.api.accounting.NorgateLiveSource.probe_capabilities",
        lambda self: {"connected": False, "databases": [], "errors": ["offline"]},
    )
    client = TestClient(app)
    caps = client.get("/api/accounting/capabilities")
    assert caps.status_code == 200
    assert caps.json()["connected"] is False
    books = client.get("/api/accounting/books")
    assert books.status_code == 200
    assert isinstance(books.json(), list)
