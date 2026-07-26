import pandas as pd
import pytest

from app.analytics.costs import CostModel
from app.core import risk_free_rates
from app.engine.backtest import apply_cost_model


def _make_series(n: int, gross_return: float = 0.0, turnover: float = 0.0, leverage: float = 1.0):
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series([gross_return] * n, index=dates)
    turn = pd.Series([turnover] * n, index=dates)
    lev = pd.Series([leverage] * n, index=dates)
    return gross, turn, lev


def test_no_leverage_means_zero_financing():
    gross, turnover, leverage = _make_series(10, gross_return=0.001, turnover=0.0, leverage=1.0)
    cm = CostModel()
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, cm)

    assert (revolver_draw == 0).all()
    assert cost_totals["total_financing"] == 0.0
    assert cost_totals["financing_expense_ratio_annualized"] == 0.0


def test_leverage_above_one_triggers_financing_and_matches_haircut():
    gross, turnover, leverage = _make_series(10, gross_return=0.0, turnover=0.0, leverage=2.0)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, cm)

    # excess = leverage - 1 = 1.0, so draw == prev_nav * collateral_haircut exactly
    assert revolver_draw.iloc[0] == pytest.approx(cm.aum * cm.collateral_haircut)
    assert cost_totals["total_financing"] > 0
    assert (net_returns < 0).all()  # financing cost with zero gross return -> negative net


def test_mer_drags_nav_down_with_no_trading_or_leverage():
    gross, turnover, leverage = _make_series(252, gross_return=0.0, turnover=0.0, leverage=1.0)
    cm = CostModel(mer_annual=0.02, commission_bps=0.0, slippage_bps=0.0, financing_base_rate=0.0, financing_spread=0.0)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, cm)

    # over ~1 year, NAV should have dropped roughly by the MER (2%)
    total_return = nav.iloc[-1] / cm.aum - 1
    assert total_return == pytest.approx(-0.02, abs=0.002)
    assert cost_totals["mer_realized_annualized"] == pytest.approx(0.02, abs=0.001)


def test_turnover_triggers_trading_cost():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    gross = pd.Series([0.0, 0.0, 0.0], index=dates)
    turnover = pd.Series([1.0, 0.0, 0.0], index=dates)  # full turnover on day 1 only
    leverage = pd.Series([1.0, 1.0, 1.0], index=dates)
    cm = CostModel(commission_bps=10.0, slippage_bps=0.0, mer_annual=0.0, financing_base_rate=0.0, financing_spread=0.0)

    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, cm)

    assert cost_totals["total_commission"] == pytest.approx(cm.aum * 1.0 * 10.0 / 10_000)
    assert net_returns.iloc[0] < 0
    assert net_returns.iloc[1] == pytest.approx(0.0)


def test_zero_cost_model_matches_zero_cost_constant():
    from app.analytics.costs import ZERO_COST

    gross, turnover, leverage = _make_series(5, gross_return=0.01, turnover=0.5, leverage=1.5)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, ZERO_COST)

    assert net_returns.equals(gross)
    assert cost_totals["total_expense_ratio_annualized"] == 0.0


def test_financing_uses_historical_rate_series_when_synced(tmp_path, monkeypatch):
    # Two flat-rate regimes spliced together: 0% for the first half, 10% for the second --
    # financing charged on identical leverage/draw should differ day-to-day accordingly,
    # rather than using one flat `financing_base_rate` for the whole backtest.
    dates = pd.date_range("2024-01-01", periods=10, freq="B")
    rate_path = tmp_path / "risk_free_rate_daily.parquet"
    pd.DataFrame(
        {"rate_pct": [0.0] * 5 + [10.0] * 5},
        index=pd.date_range("2024-01-01", periods=10, freq="D"),
    ).to_parquet(rate_path)
    monkeypatch.setattr(risk_free_rates, "RATE_PATH", rate_path)

    gross, turnover, leverage = _make_series(10, gross_return=0.0, turnover=0.0, leverage=2.0)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, financing_spread=0.0)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, cm)

    assert net_returns.iloc[0] == pytest.approx(0.0)  # 0% base rate -> no financing drag
    assert net_returns.iloc[-1] < net_returns.iloc[0]  # 10% base rate -> real financing drag


def test_zero_cost_model_ignores_historical_rate_even_when_synced(tmp_path, monkeypatch):
    from app.analytics.costs import ZERO_COST

    rate_path = tmp_path / "risk_free_rate_daily.parquet"
    pd.DataFrame(
        {"rate_pct": [10.0] * 10},
        index=pd.date_range("2024-01-01", periods=10, freq="D"),
    ).to_parquet(rate_path)
    monkeypatch.setattr(risk_free_rates, "RATE_PATH", rate_path)

    gross, turnover, leverage = _make_series(5, gross_return=0.01, turnover=0.5, leverage=1.5)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(gross, turnover, leverage, ZERO_COST)

    assert net_returns.equals(gross)
    assert cost_totals["total_expense_ratio_annualized"] == 0.0
