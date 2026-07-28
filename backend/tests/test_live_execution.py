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
