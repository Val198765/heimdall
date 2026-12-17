from fastapi.testclient import TestClient

from app.core import blotter_store
from app.core.blotter_store import BlotterEntry, BlotterTrade
from app.live.ibkr_client import AccountSnapshot, OrderStatusSnapshot, PositionDetail
from app.live.reconciliation import build_reconciliation_report


def _entry(
    trades: list[BlotterTrade],
    *,
    entry_id: str = "entry-1",
    portfolio_id: str = "p1",
) -> BlotterEntry:
    return BlotterEntry(
        id=entry_id,
        timestamp="2026-08-03T20:00:00+00:00",
        portfolio_id=portfolio_id,
        portfolio_name="Test Portfolio",
        target_weights={},
        trades=trades,
        net_liquidation=50_000.0,
    )


def _trade(
    symbol: str = "AAA",
    side: str = "BUY",
    quantity: float = 10.0,
    *,
    order_id: int | None = 1,
    order_status: str | None = "Filled",
    filled: float | None = 10.0,
    avg_fill_price: float | None = 100.0,
    price: float = 100.0,
) -> BlotterTrade:
    return BlotterTrade(
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        market_value=quantity * price,
        order_id=order_id,
        order_status=order_status,
        filled=filled,
        avg_fill_price=avg_fill_price,
    )


def _account(
    positions: dict[str, float] | None = None,
    *,
    net_liquidation: float = 50_000.0,
    total_cash_value: float = 10_000.0,
    account_id: str = "DU1234567",
    with_details: bool = True,
) -> AccountSnapshot:
    positions = positions or {}
    details = []
    if with_details:
        for symbol, qty in positions.items():
            details.append(
                PositionDetail(
                    symbol=symbol,
                    quantity=qty,
                    market_price=100.0,
                    market_value=qty * 100.0,
                    average_cost=90.0,
                    unrealized_pnl=qty * 10.0,
                    realized_pnl=0.0,
                    con_id=1,
                )
            )
    return AccountSnapshot(
        net_liquidation=net_liquidation,
        total_cash_value=total_cash_value,
        buying_power=40_000.0,
        positions=positions,
        account_id=account_id,
        base_currency="USD",
        cash_by_currency={"USD": total_cash_value},
        position_details=details,
    )


def _codes(report) -> list[str]:
    return [c.code for c in report.checks]


# ---------------------------------------------------------------------------
# Pure report builder
# ---------------------------------------------------------------------------


def test_matching_position_produces_no_position_or_order_findings():
    report = build_reconciliation_report(
        account=_account({"AAA": 10.0}),
        blotter_entries=[_entry([_trade()])],
        open_orders=[],
    )

    assert report.ok is True
    assert report.read_only is True
    assert report.as_of
    assert report.account is not None
    assert report.account.net_liquidation == 50_000.0
    assert report.account.positions[0].symbol == "AAA"
    assert report.account.positions[0].quantity == 10.0
    assert report.cash_summary is not None
    assert report.cash_summary.total_cash_value == 10_000.0
    assert report.cash_summary.cash_by_currency == {"USD": 10_000.0}
    assert len(report.blotter_trades) == 1
    assert report.blotter_trades[0].symbol == "AAA"
    assert report.positions[0].matches is True
    assert report.positions[0].difference == 0.0
    assert report.checks == []
    assert report.limitations  # limitation text is explicit


def test_prior_position_difference_and_orphan_position_are_informational():
    report = build_reconciliation_report(
        account=_account({"AAA": 25.0, "CCC": 5.0}),
        blotter_entries=[_entry([_trade()])],
    )

    by_symbol = {p.symbol: p for p in report.positions}
    assert by_symbol["AAA"].broker_quantity == 25.0
    assert by_symbol["AAA"].blotter_filled_net_quantity == 10.0
    assert by_symbol["AAA"].difference == 15.0
    assert by_symbol["AAA"].matches is False
    assert by_symbol["CCC"].broker_quantity == 5.0
    assert by_symbol["CCC"].blotter_filled_net_quantity == 0.0

    checks = {(c.code, c.symbol): c for c in report.checks}
    assert ("position_difference", "AAA") in checks
    assert checks[("position_difference", "AAA")].severity == "info"
    assert ("orphan_broker_position", "CCC") in checks
    assert checks[("orphan_broker_position", "CCC")].severity == "info"


def test_missing_order_id_and_missing_fill_are_flagged_as_warnings():
    report = build_reconciliation_report(
        account=_account({}),
        blotter_entries=[
            _entry(
                [
                    _trade(order_id=None, order_status=None, filled=None),
                    _trade(order_id=2, order_status="Submitted", filled=None),
                ]
            )
        ],
    )

    codes = _codes(report)
    assert "missing_order_id" in codes
    assert "missing_fill" in codes
    missing_id = next(c for c in report.checks if c.code == "missing_order_id")
    assert missing_id.severity == "warning"
    missing_fill = next(c for c in report.checks if c.code == "missing_fill")
    assert missing_fill.severity == "warning"
    assert missing_fill.order_id == 2


def test_order_status_and_fill_mismatches_and_untracked_orders():
    open_orders = [
        OrderStatusSnapshot(
            order_id=1,
            symbol="AAA",
            action="BUY",
            order_type="MOC",
            quantity=10.0,
            filled=10.0,
            remaining=0.0,
            status="Filled",
            avg_fill_price=100.0,
        ),
        OrderStatusSnapshot(
            order_id=7,
            symbol="BBB",
            action="SELL",
            order_type="MOC",
            quantity=3.0,
            filled=0.0,
            remaining=3.0,
            status="Submitted",
            avg_fill_price=0.0,
        ),
    ]
    report = build_reconciliation_report(
        account=_account({"AAA": 10.0}),
        blotter_entries=[
            _entry(
                [
                    _trade(order_id=1, order_status="Submitted", filled=5.0),
                    _trade(symbol="CCC", order_id=99, order_status="Submitted", filled=0.0),
                ]
            )
        ],
        open_orders=open_orders,
    )

    codes = _codes(report)
    assert "order_status_mismatch" in codes
    assert "filled_quantity_mismatch" in codes
    assert "broker_order_not_in_blotter" in codes
    assert "order_not_open" in codes
    assert len(report.open_orders) == 2
    status_mismatch = next(c for c in report.checks if c.code == "order_status_mismatch")
    assert status_mismatch.order_id == 1
    assert status_mismatch.severity == "warning"
    untracked = next(c for c in report.checks if c.code == "broker_order_not_in_blotter")
    assert untracked.order_id == 7


def test_open_orders_error_is_surfaced_as_warning_without_failing_report():
    report = build_reconciliation_report(
        account=_account({"AAA": 10.0}),
        blotter_entries=[_entry([_trade()])],
        open_orders=[],
        open_orders_error="Gateway timeout",
    )

    assert report.ok is True
    warning = next(c for c in report.checks if c.code == "open_orders_unavailable")
    assert warning.severity == "warning"
    assert "Gateway timeout" in warning.message


def test_positions_fall_back_to_account_positions_when_details_empty():
    report = build_reconciliation_report(
        account=_account({"AAA": 4.0}, with_details=False),
        blotter_entries=[],
    )

    assert report.account is not None
    assert report.account.positions[0].symbol == "AAA"
    assert report.account.positions[0].quantity == 4.0
    assert "orphan_broker_position" in _codes(report)


# ---------------------------------------------------------------------------
# API endpoint
# ---------------------------------------------------------------------------


def test_reconciliation_endpoint_is_read_only_and_reports_broker_vs_blotter(
    client: TestClient, fake_ibkr_adapter
):
    fake_ibkr_adapter.account_snapshot = _account(
        {"AAA": 25.0, "CCC": 5.0}, net_liquidation=60_000.0, total_cash_value=12_000.0
    )
    fake_ibkr_adapter.open_orders = [
        OrderStatusSnapshot(
            order_id=1,
            symbol="AAA",
            action="BUY",
            order_type="MOC",
            quantity=10.0,
            filled=0.0,
            remaining=10.0,
            status="Submitted",
            avg_fill_price=0.0,
        )
    ]
    blotter_store.record_entry(
        portfolio_id="p1",
        portfolio_name="Test Portfolio",
        target_weights={"AAA": 1.0},
        trades=[_trade(order_id=1, order_status="Filled", filled=10.0)],
        net_liquidation=50_000.0,
    )

    resp = client.get("/api/live/reconciliation").json()
    assert resp["ok"] is True
    assert resp["read_only"] is True
    assert resp["account"]["account_id"] == "DU1234567"
    assert resp["account"]["net_liquidation"] == 60_000.0
    assert {p["symbol"] for p in resp["account"]["positions"]} == {"AAA", "CCC"}
    assert resp["cash_summary"]["total_cash_value"] == 12_000.0
    assert len(resp["blotter_trades"]) == 1
    assert resp["blotter_trades"][0]["order_id"] == 1
    assert len(resp["open_orders"]) == 1
    assert resp["limitations"]
    codes = {c["code"] for c in resp["checks"]}
    assert "position_difference" in codes
    assert "orphan_broker_position" in codes
    assert "order_status_mismatch" in codes
    # Read-only: no submission/cancel path was touched.
    assert fake_ibkr_adapter.submitted == []
    assert fake_ibkr_adapter.cancel_all_called is False
    assert len(fake_ibkr_adapter.open_orders) == 1


def test_reconciliation_endpoint_surfaces_account_connection_failure(
    client: TestClient, fake_ibkr_adapter, monkeypatch
):
    def _raise(self):
        raise ConnectionRefusedError("The remote computer refused the network connection")

    monkeypatch.setattr(fake_ibkr_adapter, "get_account", _raise)
    resp = client.get("/api/live/reconciliation").json()
    assert resp["ok"] is False
    assert resp["read_only"] is True
    assert "refused" in resp["error"]
    assert fake_ibkr_adapter.cancel_all_called is False


def test_reconciliation_endpoint_degrades_when_open_orders_fail(
    client: TestClient, fake_ibkr_adapter, monkeypatch
):
    fake_ibkr_adapter.account_snapshot = _account({"AAA": 10.0})
    blotter_store.record_entry(
        portfolio_id="p1",
        portfolio_name="Test Portfolio",
        target_weights={"AAA": 1.0},
        trades=[_trade(order_id=1, order_status="Filled", filled=10.0)],
        net_liquidation=50_000.0,
    )

    def _raise_orders(self):
        raise TimeoutError("open orders timed out")

    monkeypatch.setattr(fake_ibkr_adapter, "list_open_orders", _raise_orders)
    resp = client.get("/api/live/reconciliation").json()
    assert resp["ok"] is True
    assert resp["open_orders"] == []
    warning = next(c for c in resp["checks"] if c["code"] == "open_orders_unavailable")
    assert warning["severity"] == "warning"
    assert "timed out" in warning["message"]
