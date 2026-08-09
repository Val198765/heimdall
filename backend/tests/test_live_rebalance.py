from app.live.rebalance import compute_rebalance_stats, generate_trade_list


def test_flat_start_buys_into_full_target():
    trades = generate_trade_list(
        target_weights={"AAA": 0.6, "BBB": 0.4},
        current_positions={},
        prices={"AAA": 100.0, "BBB": 50.0},
        net_liquidation=10_000.0,
    )
    by_symbol = {t.symbol: t for t in trades}
    assert by_symbol["AAA"].side == "BUY"
    assert by_symbol["AAA"].quantity == 60  # 0.6 * 10000 / 100
    assert by_symbol["BBB"].side == "BUY"
    assert by_symbol["BBB"].quantity == 80  # 0.4 * 10000 / 50


def test_symbol_dropped_from_target_is_fully_sold():
    trades = generate_trade_list(
        target_weights={"AAA": 1.0},
        current_positions={"AAA": 50.0, "ZZZ": 20.0},
        prices={"AAA": 100.0, "ZZZ": 10.0},
        net_liquidation=10_000.0,
    )
    by_symbol = {t.symbol: t for t in trades}
    assert by_symbol["ZZZ"].side == "SELL"
    assert by_symbol["ZZZ"].quantity == 20
    assert by_symbol["ZZZ"].target_qty == 0


def test_already_at_target_produces_no_trades():
    trades = generate_trade_list(
        target_weights={"AAA": 1.0},
        current_positions={"AAA": 100.0},
        prices={"AAA": 100.0},
        net_liquidation=10_000.0,
    )
    assert trades == []


def test_partial_holdings_rebalance_across_different_book():
    # Account holds a completely different prior allocation than the new target.
    trades = generate_trade_list(
        target_weights={"AAA": 0.5, "BBB": 0.5},
        current_positions={"CCC": 200.0},
        prices={"AAA": 100.0, "BBB": 100.0, "CCC": 25.0},
        net_liquidation=10_000.0,
    )
    by_symbol = {t.symbol: t for t in trades}
    assert by_symbol["CCC"].side == "SELL"
    assert by_symbol["CCC"].quantity == 200
    assert by_symbol["AAA"].side == "BUY"
    assert by_symbol["BBB"].side == "BUY"


def test_gross_leverage_cap_scales_down_targets():
    trades = generate_trade_list(
        target_weights={"AAA": 1.0, "BBB": 1.0},  # 2.0x gross
        current_positions={},
        prices={"AAA": 100.0, "BBB": 100.0},
        net_liquidation=10_000.0,
        max_gross_leverage=1.0,
    )
    by_symbol = {t.symbol: t for t in trades}
    # scale = 1.0 / 2.0 -> each leg targets 0.5x, not 1.0x
    assert by_symbol["AAA"].quantity == 50
    assert by_symbol["BBB"].quantity == 50


def test_leverage_above_one_actually_applies_when_min_cash_is_zero():
    # 150% raw gross demand, leverage cap raised to 1.5x, no cash reserve -- should land at the
    # full 150%, not get silently clipped to 100% the way `min(leverage, 1 - min_cash)` would.
    trades = generate_trade_list(
        target_weights={"AAA": 1.0, "BBB": 0.5},
        current_positions={},
        prices={"AAA": 100.0, "BBB": 100.0},
        net_liquidation=10_000.0,
        min_cash_pct=0.0,
        max_gross_leverage=1.5,
    )
    by_symbol = {t.symbol: t for t in trades}
    assert by_symbol["AAA"].quantity == 100  # 1.0 * 10,000 / 100, unscaled
    assert by_symbol["BBB"].quantity == 50  # 0.5 * 10,000 / 100, unscaled


def test_min_cash_pct_reserves_cash():
    trades = generate_trade_list(
        target_weights={"AAA": 1.0},
        current_positions={},
        prices={"AAA": 100.0},
        net_liquidation=10_000.0,
        min_cash_pct=0.2,
    )
    by_symbol = {t.symbol: t for t in trades}
    # investable_fraction = 0.8 -> target 8000 / 100 = 80 shares, not 100
    assert by_symbol["AAA"].quantity == 80


def test_zero_price_holds_prior_quantity():
    trades = generate_trade_list(
        target_weights={"AAA": 1.0},
        current_positions={"AAA": 10.0},
        prices={"AAA": 0.0},
        net_liquidation=10_000.0,
    )
    assert trades == []


def test_stats_reflect_full_rebalance_from_flat():
    target_weights = {"AAA": 0.6, "BBB": 0.4}
    current_positions: dict[str, float] = {}
    prices = {"AAA": 100.0, "BBB": 50.0}
    trades = generate_trade_list(target_weights, current_positions, prices, 10_000.0)

    stats = compute_rebalance_stats(trades, target_weights, current_positions, prices, 10_000.0)

    assert stats.gross_exposure_before == 0.0
    assert stats.net_exposure_before == 0.0
    assert abs(stats.gross_exposure_after - 1.0) < 1e-9
    assert abs(stats.net_exposure_after - 1.0) < 1e-9
    # 60 shares @ 100 + 80 shares @ 50 == 10,000 of turnover, all of NAV since starting flat.
    assert abs(stats.turnover_dollars - 10_000.0) < 1e-9


def test_stats_after_exposure_reflects_leverage_scaling_even_for_untouched_symbol():
    # AAA is already exactly at its (unscaled) target, so it never appears in the trade list --
    # but the leverage cap still needs to scale its contribution to "after" exposure down, same
    # as every other symbol.
    target_weights = {"AAA": 1.0, "BBB": 1.0}  # 2.0x gross, capped to 1.0x
    current_positions = {"AAA": 50.0}
    prices = {"AAA": 100.0, "BBB": 100.0}
    trades = generate_trade_list(
        target_weights, current_positions, prices, 10_000.0, max_gross_leverage=1.0
    )

    stats = compute_rebalance_stats(
        trades, target_weights, current_positions, prices, 10_000.0, max_gross_leverage=1.0
    )

    # scale = 1.0 / 2.0 -> after weights are 0.5/0.5, not the raw 1.0/1.0 in target_weights.
    assert abs(stats.gross_exposure_after - 1.0) < 1e-9
    assert abs(stats.net_exposure_after - 1.0) < 1e-9
    assert abs(stats.gross_exposure_before - 0.5) < 1e-9
