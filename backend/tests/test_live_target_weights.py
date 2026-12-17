from app.core.portfolio_store import SavedPortfolio, SavedPortfolioSleeve
from app.live import target_weights as target_weights_mod
from app.live.target_weights import compute_live_target_weights, latest_close_prices
from tests.conftest import EQUAL_WEIGHT_CODE, FakeFeed


def test_compute_live_target_weights_blends_by_sleeve_capital_weight(fake_feed: FakeFeed):
    portfolio = SavedPortfolio(
        name="Test Blend",
        benchmark_symbol="SPY",
        sleeves=[
            SavedPortfolioSleeve(
                name="equal_weight", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=0.5,
            ),
            SavedPortfolioSleeve(
                name="equal_weight_2", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=0.5,
            ),
        ],
    )

    weights = compute_live_target_weights(portfolio, fake_feed, as_of=__import__("datetime").date(2024, 3, 1))

    # Both sleeves independently equal-weight AAA/BBB (0.5/0.5), each sleeve gets half the
    # book's capital -- so the blended target should land back at equal weight overall.
    assert weights["AAA"] == weights["BBB"]
    assert abs(sum(weights.values()) - 1.0) < 1e-9


def test_compute_live_target_weights_preserves_shorts_and_single_sleeve_overrides(fake_feed: FakeFeed):
    from datetime import date

    code = """
STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.5,
    "min_cash_pct": 0.1,
    "rebalance_frequency": "monthly",
}
WARMUP_DAYS = 30

def on_rebalance(snapshot):
    return {"AAA": 0.5, "BBB": -0.25}
"""
    portfolio = SavedPortfolio(
        name="Short Book",
        benchmark_symbol="SPY",
        sleeves=[
            SavedPortfolioSleeve(
                name="ls", code=code, symbols=["AAA", "BBB"], weight=1.0,
            ),
        ],
    )
    target = target_weights_mod.compute_live_target_portfolio(
        portfolio, fake_feed, as_of=date(2024, 3, 1)
    )
    assert target.target_weights["AAA"] == 0.5
    assert target.target_weights["BBB"] == -0.25
    assert target.max_gross_leverage == 1.5
    assert target.min_cash_pct == 0.1
    assert target.rebalance_frequency == "monthly"
    assert target.diagnostics["engine"] == "accounting"
    assert target.diagnostics["sleeves"][0]["warmup_days"] == 30
    assert target.prices["AAA"] > 0 and target.prices["BBB"] == 100.0


def test_compute_live_target_weights_uses_accounting_signal_path_not_legacy_engine(
    fake_feed: FakeFeed, monkeypatch
):
    """Live targets must share the unified accounting-engine signal path (same data,
    point-in-time membership, overrides) -- not the legacy vectorised engine/sleeve path."""
    import app.engine.sleeves as legacy_sleeves
    from datetime import date

    def _fail(*args, **kwargs):
        raise AssertionError("legacy compute_sleeve_returns must not be used for live targets")

    monkeypatch.setattr(legacy_sleeves, "compute_sleeve_returns", _fail)
    portfolio = SavedPortfolio(
        name="Test Blend",
        benchmark_symbol="SPY",
        sleeves=[
            SavedPortfolioSleeve(name="a", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=0.5),
            SavedPortfolioSleeve(name="b", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=0.5),
        ],
    )
    weights = compute_live_target_weights(portfolio, fake_feed, as_of=date(2024, 3, 1))
    assert weights["AAA"] == weights["BBB"] > 0


def test_compute_live_target_weights_supports_index_universe(fake_feed: FakeFeed):
    from datetime import date

    portfolio = SavedPortfolio(
        name="Index Blend",
        benchmark_symbol="SPY",
        sleeves=[
            SavedPortfolioSleeve(
                name="eq", code=EQUAL_WEIGHT_CODE, universe_index="TEST_INDEX", weight=1.0,
            ),
        ],
    )
    weights = compute_live_target_weights(portfolio, fake_feed, as_of=date(2024, 3, 1))
    assert set(weights) == {"AAA", "BBB"}
    assert abs(weights["AAA"] - 0.5) < 1e-9 and abs(weights["BBB"] - 0.5) < 1e-9


def test_latest_close_prices_returns_most_recent_close(fake_feed: FakeFeed):
    from datetime import date

    prices = latest_close_prices(fake_feed, {"AAA", "BBB"}, date(2024, 3, 1))
    assert set(prices) == {"AAA", "BBB"}
    assert prices["BBB"] == 100.0  # FakeFeed: BBB is flat at 100
    assert prices["AAA"] > 100.0  # FakeFeed: AAA trends up
