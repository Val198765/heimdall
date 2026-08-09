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


def test_compute_live_target_weights_never_allows_sleeve_parallelism(fake_feed: FakeFeed, monkeypatch):
    """Regression test: `compute_sleeve_returns`'s multi-sleeve auto-parallelization forks a
    worker process, which is unsafe alongside the live ib_async.IB() connection this function
    runs next to in the real app (confirmed: caused a real SystemExit from
    `/api/live/portfolios/{id}/preview` in production before this was fixed). Must always pass
    `allow_parallel=False`, regardless of sleeve count."""
    captured = {}
    real_compute = target_weights_mod.compute_sleeve_returns

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return real_compute(*args, **kwargs)

    monkeypatch.setattr(target_weights_mod, "compute_sleeve_returns", spy)

    portfolio = SavedPortfolio(
        name="Test Blend",
        benchmark_symbol="SPY",
        sleeves=[
            SavedPortfolioSleeve(name="a", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=0.5),
            SavedPortfolioSleeve(name="b", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=0.5),
        ],
    )
    compute_live_target_weights(portfolio, fake_feed, as_of=__import__("datetime").date(2024, 3, 1))

    assert captured.get("allow_parallel") is False


def test_latest_close_prices_returns_most_recent_close(fake_feed: FakeFeed):
    from datetime import date

    prices = latest_close_prices(fake_feed, {"AAA", "BBB"}, date(2024, 3, 1))
    assert set(prices) == {"AAA", "BBB"}
    assert prices["BBB"] == 100.0  # FakeFeed: BBB is flat at 100
    assert prices["AAA"] > 100.0  # FakeFeed: AAA trends up
