import pytest
from pydantic import ValidationError

from app.core import portfolio_store
from app.core.portfolio_store import SavedPortfolio, SavedPortfolioSleeve


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")


def _sleeve(**overrides):
    defaults = dict(name="sleeve-a", code="def on_rebalance(s): return {}", symbols=["AAPL"], weight=0.5)
    defaults.update(overrides)
    return SavedPortfolioSleeve(**defaults)


def test_sleeve_requires_exactly_one_universe_source():
    with pytest.raises(ValidationError):
        SavedPortfolioSleeve(name="Bad", code="x = 1", weight=0.5)  # neither symbols nor universe_index
    with pytest.raises(ValidationError):
        SavedPortfolioSleeve(
            name="Bad", code="x = 1", symbols=["AAPL"], universe_index="S&P 500", weight=0.5
        )


def test_sleeve_layer_type_defaults_to_alpha_for_backward_compatibility():
    assert _sleeve().layer_type == "alpha"


def test_portfolio_allows_a_single_beta_layer():
    portfolio = SavedPortfolio(
        name="Core + satellite",
        benchmark_symbol="SPY",
        sleeves=[
            _sleeve(layer_type="beta"),
            _sleeve(name="sleeve-b", symbols=["MSFT"], layer_type="alpha"),
        ],
    )
    assert portfolio.sleeves[0].layer_type == "beta"
    assert portfolio.sleeves[1].layer_type == "alpha"


def test_portfolio_rejects_more_than_one_beta_layer():
    with pytest.raises(ValidationError):
        SavedPortfolio(
            name="Two betas",
            benchmark_symbol="SPY",
            sleeves=[
                _sleeve(layer_type="beta"),
                _sleeve(name="sleeve-b", symbols=["MSFT"], layer_type="beta"),
            ],
        )


def test_create_list_update_delete_roundtrip():
    assert portfolio_store.list_portfolios() == []

    created = portfolio_store.create_portfolio(
        SavedPortfolio(name="Balanced blend", benchmark_symbol="SPY", sleeves=[_sleeve()])
    )
    assert created.id != ""
    assert portfolio_store.list_portfolios() == [created]

    updated = portfolio_store.update_portfolio(
        created.id,
        SavedPortfolio(
            name="Balanced blend v2",
            benchmark_symbol="SPY",
            sleeves=[_sleeve(weight=0.6), _sleeve(name="sleeve-b", symbols=["MSFT"], weight=0.4)],
        ),
    )
    assert updated is not None
    assert updated.name == "Balanced blend v2"
    assert updated.id == created.id
    assert len(updated.sleeves) == 2

    assert portfolio_store.update_portfolio("nonexistent-id", updated) is None

    assert portfolio_store.delete_portfolio(created.id) is True
    assert portfolio_store.list_portfolios() == []
    assert portfolio_store.delete_portfolio(created.id) is False
