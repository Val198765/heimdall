from app.live.execution import IBKRExecutionAdapter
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
