from app.live.costs import estimate_commission, estimate_slippage, estimate_trade_cost


def test_commission_hits_minimum_for_small_orders():
    # 10 shares @ $50 -> 0.005*10 = $0.05, far below the $1 minimum.
    assert estimate_commission(10, 50.0) == 1.00


def test_commission_scales_per_share_in_the_middle_range():
    # 1,000 shares @ $50 -> 0.005*1000 = $5.00, above the $1 min and below the 1% cap ($500).
    assert estimate_commission(1_000, 50.0) == 5.00


def test_commission_caps_at_one_percent_of_notional():
    # 100 shares @ $0.50 -> notional $50, 0.005*100 = $0.50 would be below the $1 min, but the
    # $1 min itself exceeds 1% of a $50 notional ($0.50) -- the 1% cap wins.
    assert estimate_commission(100, 0.50) == 0.50


def test_zero_quantity_or_price_has_no_cost():
    assert estimate_commission(0, 100.0) == 0.0
    assert estimate_commission(10, 0.0) == 0.0


def test_slippage_is_three_bps_of_notional_by_default():
    # 100 shares @ $100 = $10,000 notional * 3bps = $3.00
    assert estimate_slippage(100, 100.0) == 3.00


def test_trade_cost_combines_commission_and_slippage():
    # 1,000 shares @ $50: commission $5.00 (per-share), slippage 3bps * $50,000 = $15.00
    assert estimate_trade_cost(1_000, 50.0) == 20.00
