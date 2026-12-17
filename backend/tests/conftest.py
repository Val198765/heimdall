"""Shared fixtures for the API-layer tests (`test_api_*.py`).

The API routes bind `default_feed` at module-import time
(`from app.data.default_feed import default_feed`), not via FastAPI `Depends` — so tests
monkeypatch each route module's own `default_feed` name directly rather than the shared
singleton in `app.data.default_feed`, which would only affect modules imported *after* the
patch. A synthetic `FakeFeed` (deterministic prices, no live Norgate/DuckDB dependency) keeps
these tests hermetic and fast, matching the pattern already used in `test_backtest.py`."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.live.ibkr_client import AccountSnapshot, OrderStatusSnapshot
from app.live.rebalance import compute_rebalance_stats, generate_trade_list
from app.core.config import settings


@pytest.fixture(autouse=True, scope="session")
def _pin_mcp_flags_for_hermetic_tests():
    """The MCP write/live tool flags come from env (`SettingsConfigDict(env_file=".env")`,
    where an operator may legitimately have HEIMDALL_MCP_ENABLE_* set in backend/.env -- e.g.
    HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true enables the live tools in the running app). Tests
    control these flags explicitly per-test (`test_mcp_tools._enable_write_tools` /
    `_enable_live_tools`), so pin them off for the whole session: a dev's .env must never
    decide what the suite sees. Each per-test monkeypatch.setattr still saves/restores to
    these pinned values."""
    settings.mcp_enable_write_tools = False
    settings.mcp_enable_live_tools = False
    yield


class FakeFeed:
    """Deterministic synthetic feed: AAA/CCC trend up, BBB/SPY are flat, ZZZ is a seeded
    random walk (real variance -- needed for regression-based metrics to be well-defined
    against a dollar-neutral book, which is constant by construction when both legs are
    drawn from the trend/flat symbols above). "TEST_INDEX" is a fake watchlist with a fixed
    membership (no point-in-time churn needed for API-layer tests -- that's already covered
    by `test_backtest.py`)."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol in ("AAA", "CCC"):
            close = [100.0 * (1.005**i) for i in range(len(dates))]
        elif symbol == "ZZZ":
            # Seeded so every test run sees the identical walk; returns have real variance
            # (drift 0 + daily vol ~0.008) without any non-determinism.
            rng = np.random.default_rng(2024)
            rets = rng.normal(0.0, 0.008, len(dates))
            close = [100.0 * float(np.prod(1.0 + rets[: i + 1])) for i in range(len(dates))]
        else:
            close = [100.0] * len(dates)
        return pd.DataFrame(
            {"open": close, "high": close, "low": close, "close": close, "volume": 1000},
            index=dates,
        )

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return ["AAA", "BBB"] if index_symbol == "TEST_INDEX" else []

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return ["AAA", "BBB"] if index_symbol == "TEST_INDEX" else []


EQUAL_WEIGHT_CODE = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""


@pytest.fixture
def fake_feed() -> FakeFeed:
    return FakeFeed()


class FakeIBKRExecutionAdapter:
    """Stands in for `app.live.execution.IBKRExecutionAdapter` in tests -- same interface
    (`get_account`/`preview`/`submit_target_weights`), no real Gateway connection. `api/live.py`
    instantiates `IBKRExecutionAdapter()` fresh per request, so canned state and submitted
    orders are tracked at the class level rather than per-instance; `fake_ibkr_adapter` resets
    both before each test."""

    account_snapshot: AccountSnapshot = AccountSnapshot(0.0, 0.0, 0.0, {}, "DU0000000")
    open_orders: list[OrderStatusSnapshot] = []
    submitted: list = []
    cancel_all_called: bool = False

    def get_account(self) -> AccountSnapshot:
        return type(self).account_snapshot

    def list_open_orders(self) -> list[OrderStatusSnapshot]:
        return type(self).open_orders

    def cancel_all_orders(self) -> None:
        type(self).cancel_all_called = True
        type(self).open_orders = []

    def preview(
        self, target_weights, prices, min_cash_pct=0.0, max_gross_leverage=1.0,
        contract_multipliers=None, asset_classes=None,
    ):
        account = self.get_account()
        trades = generate_trade_list(
            target_weights, account.positions, prices, account.net_liquidation,
            min_cash_pct, max_gross_leverage,
            contract_multipliers=contract_multipliers, asset_classes=asset_classes,
        )
        stats = compute_rebalance_stats(
            trades, target_weights, account.positions, prices, account.net_liquidation,
            min_cash_pct, max_gross_leverage, contract_multipliers=contract_multipliers,
        )
        return account, trades, stats

    def submit_target_weights(
        self, target_weights, prices, min_cash_pct=0.0, max_gross_leverage=1.0,
        contract_multipliers=None, asset_classes=None,
    ):
        _account, trades, _stats = self.preview(
            target_weights, prices, min_cash_pct, max_gross_leverage,
            contract_multipliers, asset_classes,
        )
        type(self).submitted = trades
        # Match the real adapter's new return shape: (trades, per-order confirmations).
        confirmations = [
            {
                "order_id": i + 1, "symbol": t.symbol, "side": t.side, "quantity": t.quantity,
                "status": "Submitted", "filled": 0.0, "avg_fill_price": None,
            }
            for i, t in enumerate(trades)
        ]
        return trades, confirmations


@pytest.fixture
def fake_ibkr_adapter() -> type[FakeIBKRExecutionAdapter]:
    FakeIBKRExecutionAdapter.account_snapshot = AccountSnapshot(
        10_000.0, 5_000.0, 5_000.0, {}, "DU0000000"
    )
    FakeIBKRExecutionAdapter.open_orders = []
    FakeIBKRExecutionAdapter.submitted = []
    FakeIBKRExecutionAdapter.cancel_all_called = False
    return FakeIBKRExecutionAdapter


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch,
    fake_feed: FakeFeed,
    fake_ibkr_adapter: type[FakeIBKRExecutionAdapter],
    tmp_path,
) -> TestClient:
    """A TestClient wired to `FakeFeed` everywhere the API layer reads market data, and to a
    settings.json in an isolated temp path so tests never touch a real local settings file."""
    import app.api.backtest as backtest_mod
    import app.api.live as live_mod
    import app.api.portfolio as portfolio_mod
    import app.api.risk as risk_mod
    import app.api.strategies as strategies_mod
    from app.core import blotter_store, settings_store
    from app.main import app

    monkeypatch.setattr(backtest_mod, "default_feed", fake_feed)
    monkeypatch.setattr(portfolio_mod, "default_feed", fake_feed)
    monkeypatch.setattr(risk_mod, "default_feed", fake_feed)
    monkeypatch.setattr(strategies_mod, "default_feed", fake_feed)
    monkeypatch.setattr(live_mod, "default_feed", fake_feed)
    monkeypatch.setattr(live_mod, "IBKRExecutionAdapter", fake_ibkr_adapter)
    monkeypatch.setattr(blotter_store, "BLOTTER_PATH", tmp_path / "blotter.json")
    # The docstring above has always promised this isolation but never actually delivered it --
    # `SETTINGS_PATH` was never monkeypatched, so `load_settings()` was silently reading (and
    # `save_settings()` writing) the real `backend/data/settings.json` the whole time. Caught by
    # a real leak: manually saving `margin_mode=reg_t` through the running dev server's Settings
    # page changed what every subsequent institutional-mode test run got back.
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", tmp_path / "settings.json")

    return TestClient(app)
