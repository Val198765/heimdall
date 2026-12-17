from types import SimpleNamespace

from app.live.execution import IBKRExecutionAdapter
from app.live.ibkr_client import ExecutionSnapshot, IBKRClient, execution_snapshots_from_fills
from app.live.rebalance import TradeInstruction


def _trade(**overrides) -> TradeInstruction:
    defaults = dict(
        symbol="AAA", side="BUY", quantity=100.0, current_qty=0.0, target_qty=100.0,
        current_weight=0.0, target_weight=1.0, price=50.0, market_value=5000.0,
        estimated_commission=1.0, estimated_slippage=1.5, estimated_cost=2.5,
    )
    defaults.update(overrides)
    return TradeInstruction(**defaults)


class _StubClient:
    def __init__(self, commission: float | None):
        self._commission = commission
        self.calls: list[tuple[str, str, float]] = []

    def whatif_commission(self, symbol: str, action: str, quantity: float) -> float | None:
        self.calls.append((symbol, action, quantity))
        return self._commission


def test_enrich_commission_replaces_formula_estimate_when_ibkr_responds():
    trade = _trade()
    client = _StubClient(commission=3.42)

    enriched = IBKRExecutionAdapter._enrich_commission(client, trade)

    assert enriched.estimated_commission == 3.42
    assert enriched.commission_source == "ibkr_whatif"
    # Slippage is untouched; cost is recomputed from the new commission + the same slippage.
    assert enriched.estimated_slippage == trade.estimated_slippage
    assert enriched.estimated_cost == 3.42 + trade.estimated_slippage
    assert client.calls == [("AAA", "BUY", 100.0)]


def test_enrich_commission_keeps_formula_estimate_when_ibkr_has_no_answer():
    trade = _trade()
    client = _StubClient(commission=None)

    enriched = IBKRExecutionAdapter._enrich_commission(client, trade)

    assert enriched == trade
    assert enriched.commission_source == "formula"


def test_margin_gate_refuses_when_projected_post_trade_excess_liquidity_would_go_negative(monkeypatch):
    """The pre-trade margin gate must refuse *before any order is placed* when IBKR's own
    what-if margin deltas project the account below the $0 excess-liquidity auto-liquidation
    level -- a rebalance that would push a real account toward a forced liquidation is not
    something this path should submit."""
    import pytest

    from app.live.execution import IBKRExecutionAdapter, MarginGateError
    from app.live.ibkr_client import AccountSnapshot

    class _GateStubClient:
        port = 7497  # a recognized paper port, so only the margin gate can stop this

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

        def get_account_snapshot(self):
            return AccountSnapshot(
                net_liquidation=10_000.0, total_cash_value=2_500.0,
                buying_power=2_500.0, positions={}, excess_liquidity=1_000.0,
            )

        def whatif_margin_impact(self, symbol, action, quantity):
            # A big buy: spends cash (equity change -$5,000) and adds maintenance requirement
            # (+$1,500) -> projected excess liquidity 1,000 - 5,000 - 1,500 = -$5,500.
            return (1500.0, -5000.0)

        def place_moc_order(self, *args):
            raise AssertionError("the margin gate must refuse before any order is placed")

    adapter = IBKRExecutionAdapter()
    adapter._client = lambda: _GateStubClient()  # type: ignore[method-assign]

    with pytest.raises(MarginGateError, match="excess liquidity"):
        adapter.submit_target_weights({"AAA": 1.0}, {"AAA": 50.0})


def test_margin_gate_allows_and_returns_order_confirmations_when_projection_is_positive(monkeypatch):
    from types import SimpleNamespace

    from app.live.execution import IBKRExecutionAdapter
    from app.live.ibkr_client import AccountSnapshot

    class _StubClient:
        port = 7497

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

        def get_account_snapshot(self):
            return AccountSnapshot(
                net_liquidation=10_000.0, total_cash_value=9_000.0,
                buying_power=9_000.0, positions={}, excess_liquidity=9_000.0,
            )

        def whatif_margin_impact(self, symbol, action, quantity):
            return (100.0, -100.0)  # small net impact -> projection stays well positive

        def place_moc_order(self, symbol, action, quantity):
            return SimpleNamespace(
                order=SimpleNamespace(orderId=77),
                orderStatus=SimpleNamespace(status="Submitted", filled=0.0, avgFillPrice=None),
            )

    adapter = IBKRExecutionAdapter()
    adapter._client = lambda: _StubClient()  # type: ignore[method-assign]

    trades, confirmations = adapter.submit_target_weights({"AAA": 1.0}, {"AAA": 50.0})

    assert len(trades) == 1
    assert confirmations[0]["order_id"] == 77
    assert confirmations[0]["status"] == "Submitted"
    assert confirmations[0]["filled"] == 0.0


def _fake_fill(
    *,
    exec_id: str = "0001.1",
    symbol: str = "AAA",
    side: str = "BOT",
    shares: float = 10.0,
    price: float = 100.0,
    order_id: int = 77,
    exchange: str = "SMART",
    commission: float | None = 1.25,
    commission_currency: str = "USD",
):
    report = SimpleNamespace(
        execId=exec_id if commission is not None else "",
        commission=commission if commission is not None else 0.0,
        currency=commission_currency if commission is not None else "",
    )
    return SimpleNamespace(
        execution=SimpleNamespace(
            execId=exec_id,
            time="2026-08-03T20:00:00+00:00",
            side=side,
            shares=shares,
            price=price,
            orderId=order_id,
            exchange=exchange,
        ),
        contract=SimpleNamespace(
            symbol=symbol, secType="STK", currency="USD", lastTradeDateOrContractMonth=""
        ),
        commissionReport=report,
    )


def test_execution_snapshots_from_fills_extracts_fields_and_commission():
    fill = _fake_fill(exec_id="e1", side="SLD", commission=2.75)
    missing_commission_fill = _fake_fill(exec_id="e2", commission=None)

    snapshots = execution_snapshots_from_fills([fill, missing_commission_fill])

    assert snapshots[0].exec_id == "e1"
    assert snapshots[0].symbol == "AAA"
    assert snapshots[0].side == "SELL"
    assert snapshots[0].shares == 10.0
    assert snapshots[0].price == 100.0
    assert snapshots[0].order_id == 77
    assert snapshots[0].exchange == "SMART"
    assert snapshots[0].commission == 2.75
    assert snapshots[0].commission_currency == "USD"
    assert snapshots[1].commission is None
    assert snapshots[1].commission_currency == ""


def test_ibkr_client_get_executions_reads_req_executions_and_merges_session_commission():
    class _FakeIB:
        def __init__(self):
            self.sleep_called = 0
            self.returned = [_fake_fill(exec_id="e1", commission=None)]
            # Wrapper mutates the session Fill in place with the async CommissionReport, while
            # reqExecutions() can return a distinct blank Fill for an already-known execId.
            self.session_fills = [_fake_fill(exec_id="e1", commission=3.33)]

        def reqExecutions(self):
            return self.returned

        def sleep(self, seconds):
            self.sleep_called += 1

        def fills(self):
            return self.session_fills

    client = object.__new__(IBKRClient)
    fake_ib = _FakeIB()
    client.ib = fake_ib

    executions = client.get_executions()

    assert fake_ib.sleep_called == 1
    assert len(executions) == 1
    assert executions[0].exec_id == "e1"
    assert executions[0].commission == 3.33
    assert executions[0].symbol == "AAA"
    assert executions[0].side == "BUY"


def test_adapter_get_executions_uses_read_only_client_call():
    snapshot = ExecutionSnapshot(
        exec_id="e1", time="2026-08-03T20:00:00+00:00", symbol="AAA", side="BUY",
        shares=10.0, price=100.0, order_id=77, exchange="SMART", commission=1.25,
        commission_currency="USD",
    )
    called: list[bool] = []

    class _StubExecutionClient:
        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

        def get_executions(self):
            called.append(True)
            return [snapshot]

    adapter = IBKRExecutionAdapter()
    adapter._client = lambda: _StubExecutionClient()  # type: ignore[method-assign]

    executions = adapter.get_executions()

    assert called == [True]
    assert executions == [snapshot]
