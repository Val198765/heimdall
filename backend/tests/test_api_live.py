import pytest
from fastapi.testclient import TestClient

from app.core import nav_history_store, portfolio_store
from app.live.ibkr_client import AccountSnapshot, OrderStatusSnapshot, PositionDetail
from tests.conftest import EQUAL_WEIGHT_CODE, FakeIBKRExecutionAdapter


@pytest.fixture(autouse=True)
def isolated_portfolio_store(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")


@pytest.fixture(autouse=True)
def isolated_nav_history_store(tmp_path, monkeypatch):
    monkeypatch.setattr(nav_history_store, "NAV_HISTORY_PATH", tmp_path / "nav_history.json")


def _create_portfolio() -> str:
    portfolio = portfolio_store.create_portfolio(
        portfolio_store.SavedPortfolio(
            name="Live Test Blend",
            benchmark_symbol="SPY",
            sleeves=[
                portfolio_store.SavedPortfolioSleeve(
                    name="equal_weight", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=1.0,
                ),
            ],
        )
    )
    return portfolio.id


def test_get_account_returns_broker_positions(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=50_000.0, total_cash_value=10_000.0, buying_power=40_000.0,
        positions={"AAA": 25.0},
        position_details=[
            PositionDetail(
                symbol="AAA", quantity=25.0, market_price=10.0, market_value=250.0,
                average_cost=9.0, unrealized_pnl=25.0, realized_pnl=0.0, con_id=123,
            )
        ],
        account_id="DU1234567",
    )
    resp = client.get("/api/live/account").json()
    assert resp["ok"] is True
    assert resp["connected"] is True
    assert resp["account_id"] == "DU1234567"
    assert resp["net_liquidation"] == 50_000.0
    assert resp["positions"] == [
        {
            "symbol": "AAA", "quantity": 25.0, "market_price": 10.0, "market_value": 250.0,
            "average_cost": 9.0, "unrealized_pnl": 25.0, "realized_pnl": 0.0,
        }
    ]


def test_get_account_surfaces_ibkr_real_margin_figures(client: TestClient, fake_ibkr_adapter):
    # These are IBKR's own broker-computed numbers (accountSummary()'s MaintMarginReq/
    # InitMarginReq/AvailableFunds/ExcessLiquidity/Cushion) -- the actual margin-call
    # enforcement mechanism for a live/paper account, distinct from the backtest-only Reg T
    # simulation in engine/margin_ledger.py.
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=50_000.0, total_cash_value=10_000.0, buying_power=40_000.0,
        positions={}, account_id="DU1234567",
        maint_margin_req=12_000.0, init_margin_req=20_000.0,
        available_funds=30_000.0, excess_liquidity=38_000.0, cushion=0.76,
    )
    resp = client.get("/api/live/account").json()
    assert resp["maint_margin_req"] == 12_000.0
    assert resp["init_margin_req"] == 20_000.0
    assert resp["available_funds"] == 30_000.0
    assert resp["excess_liquidity"] == 38_000.0
    assert resp["cushion"] == 0.76


def test_get_account_records_append_only_nav_snapshots(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=50_000.0, total_cash_value=10_000.0, buying_power=40_000.0, positions={},
    )
    client.get("/api/live/account")
    history = nav_history_store.load_nav_history()
    assert len(history) == 1
    assert history[0].net_liquidation == 50_000.0

    # A second poll the same day appends (append-only -- intraday history is preserved), it
    # doesn't overwrite the earlier snapshot.
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=50_100.0, total_cash_value=10_000.0, buying_power=40_000.0, positions={},
    )
    client.get("/api/live/account")
    history = nav_history_store.load_nav_history()
    assert len(history) == 2
    assert [h.net_liquidation for h in history] == [50_000.0, 50_100.0]


def test_ex_post_performance_reports_insufficient_history_initially(client: TestClient, fake_ibkr_adapter):
    resp = client.get("/api/live/ex-post-performance").json()
    assert resp["ok"] is False
    assert resp["n_days"] == 0


def test_get_account_connection_failure_reports_disconnected(
    client: TestClient, fake_ibkr_adapter, monkeypatch: pytest.MonkeyPatch
):
    def _raise_connection_error(self):
        raise ConnectionRefusedError("The remote computer refused the network connection")

    monkeypatch.setattr(fake_ibkr_adapter, "get_account", _raise_connection_error)
    resp = client.get("/api/live/account").json()
    assert resp["ok"] is False
    assert resp["connected"] is False
    assert "refused" in resp["error"]


def test_get_open_orders_returns_account_wide_book(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.open_orders = [
        OrderStatusSnapshot(
            order_id=1, symbol="AAA", action="BUY", order_type="MOC", quantity=60,
            filled=0, remaining=60, status="Submitted", avg_fill_price=0.0,
        ),
    ]
    resp = client.get("/api/live/orders").json()
    assert resp["ok"] is True
    assert len(resp["orders"]) == 1
    assert resp["orders"][0]["symbol"] == "AAA"
    assert resp["orders"][0]["order_type"] == "MOC"


def test_preview_computes_trades_without_submitting(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(10_000.0, 10_000.0, 10_000.0, {})
    portfolio_id = _create_portfolio()

    resp = client.get(f"/api/live/portfolios/{portfolio_id}/preview").json()

    assert resp["ok"] is True, resp.get("error")
    assert resp["submitted"] is False
    assert len(resp["trades"]) > 0
    assert resp["signal_date"]
    assert fake_ibkr_adapter.submitted == []  # preview must never place orders


def test_rebalance_submits_and_reconciles_against_existing_holdings(client: TestClient, fake_ibkr_adapter):
    # Account already holds a completely different symbol than the target portfolio.
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=10_000.0, total_cash_value=2_500.0, buying_power=2_500.0,
        positions={"CCC": 50.0},
    )
    portfolio_id = _create_portfolio()

    resp = client.post(f"/api/live/portfolios/{portfolio_id}/rebalance").json()

    assert resp["ok"] is True, resp.get("error")
    assert resp["submitted"] is True
    symbols_traded = {t["symbol"] for t in resp["trades"]}
    assert "CCC" in symbols_traded  # existing holding gets liquidated
    assert {"AAA", "BBB"} <= symbols_traded  # new target gets bought
    assert fake_ibkr_adapter.submitted == FakeIBKRExecutionAdapter.submitted


def test_preview_uses_broker_position_mark_when_vendor_data_lacks_a_held_name(
    client: TestClient, fake_ibkr_adapter, monkeypatch: pytest.MonkeyPatch
):
    import pandas as pd

    import app.api.live as live_mod
    from tests.conftest import FakeFeed

    class PartialFeed(FakeFeed):
        def get_eod_bars(self, symbol, start, end):
            if symbol == "ZZZ":
                return pd.DataFrame()
            return super().get_eod_bars(symbol, start, end)

    monkeypatch.setattr(live_mod, "default_feed", PartialFeed())
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=10_000.0, total_cash_value=5_000.0, buying_power=5_000.0,
        positions={"ZZZ": 10.0}, account_id="DU1234567",
        position_details=[
            PositionDetail(
                symbol="ZZZ", quantity=10.0, market_price=42.0, market_value=420.0,
                average_cost=40.0, unrealized_pnl=20.0, realized_pnl=0.0, con_id=1,
            )
        ],
    )
    portfolio_id = _create_portfolio()
    resp = client.get(f"/api/live/portfolios/{portfolio_id}/preview").json()
    assert resp["ok"] is True, resp.get("error")
    by_symbol = {t["symbol"]: t for t in resp["trades"]}
    assert by_symbol["ZZZ"]["side"] == "SELL"
    assert by_symbol["ZZZ"]["price"] == 42.0


def test_unknown_portfolio_id_returns_error(client: TestClient, fake_ibkr_adapter):
    resp = client.get("/api/live/portfolios/nonexistent/preview").json()
    assert resp["ok"] is False
    assert "nonexistent" in resp["error"]


def test_ex_ante_risk_does_not_touch_the_broker(client: TestClient, fake_ibkr_adapter, monkeypatch):
    # Break the fake adapter's get_account -- if the risk endpoint ever calls it, this test
    # fails loudly instead of silently passing on cached/lucky state.
    def _fail_if_called(self):
        raise AssertionError("Ex-ante risk must never touch the broker.")

    monkeypatch.setattr(fake_ibkr_adapter, "get_account", _fail_if_called)
    portfolio_id = _create_portfolio()

    resp = client.get(f"/api/live/portfolios/{portfolio_id}/risk").json()

    assert resp["ok"] is True, resp.get("error")
    assert len(resp["metrics"]) > 0
    assert {m["window"] for m in resp["metrics"]} <= {"1M", "3M", "6M", "1Y"}


def test_rebalance_records_a_blotter_entry(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(
        net_liquidation=10_000.0, total_cash_value=10_000.0, buying_power=10_000.0, positions={},
    )
    portfolio_id = _create_portfolio()

    resp = client.post(f"/api/live/portfolios/{portfolio_id}/rebalance").json()
    assert resp["ok"] is True, resp.get("error")

    blotter = client.get("/api/live/blotter").json()
    assert blotter["ok"] is True
    assert len(blotter["entries"]) == 1
    entry = blotter["entries"][0]
    assert entry["portfolio_id"] == portfolio_id
    assert entry["portfolio_name"] == "Live Test Blend"
    assert entry["net_liquidation"] == 10_000.0
    assert len(entry["trades"]) > 0


def test_preview_does_not_record_a_blotter_entry(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.account_snapshot = AccountSnapshot(10_000.0, 10_000.0, 10_000.0, {})
    portfolio_id = _create_portfolio()

    client.get(f"/api/live/portfolios/{portfolio_id}/preview")

    blotter = client.get("/api/live/blotter").json()
    assert blotter["entries"] == []


def test_blotter_empty_when_nothing_ever_submitted(client: TestClient):
    resp = client.get("/api/live/blotter").json()
    assert resp["ok"] is True
    assert resp["entries"] == []


def test_cancel_all_orders(client: TestClient, fake_ibkr_adapter):
    fake_ibkr_adapter.open_orders = [
        OrderStatusSnapshot(
            order_id=1, symbol="AAA", action="BUY", order_type="MOC", quantity=60,
            filled=0, remaining=60, status="Submitted", avg_fill_price=0.0,
        ),
    ]
    resp = client.post("/api/live/orders/cancel-all").json()
    assert resp["ok"] is True
    assert fake_ibkr_adapter.cancel_all_called is True
    assert client.get("/api/live/orders").json()["orders"] == []
