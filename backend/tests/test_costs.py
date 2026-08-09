import pandas as pd
import pytest

from app.analytics.costs import CostModel, effective_short_borrow_bps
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
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)

    assert (revolver_draw == 0).all()
    assert cost_totals["total_financing"] == 0.0
    assert cost_totals["financing_expense_ratio_annualized"] == 0.0


def test_leverage_above_one_triggers_financing_and_matches_haircut():
    gross, turnover, leverage = _make_series(10, gross_return=0.0, turnover=0.0, leverage=2.0)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0)
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)

    # excess = leverage - 1 = 1.0, so draw == prev_nav * collateral_haircut exactly
    assert revolver_draw.iloc[0] == pytest.approx(cm.aum * cm.collateral_haircut)
    assert cost_totals["total_financing"] > 0
    assert (net_returns < 0).all()  # financing cost with zero gross return -> negative net


def test_mer_drags_nav_down_with_no_trading_or_leverage():
    gross, turnover, leverage = _make_series(252, gross_return=0.0, turnover=0.0, leverage=1.0)
    cm = CostModel(mer_annual=0.02, commission_bps=0.0, slippage_bps=0.0, financing_base_rate=0.0, financing_spread=0.0)
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)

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

    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)

    assert cost_totals["total_commission"] == pytest.approx(cm.aum * 1.0 * 10.0 / 10_000)
    assert net_returns.iloc[0] < 0
    assert net_returns.iloc[1] == pytest.approx(0.0)


def test_zero_cost_model_matches_zero_cost_constant():
    from app.analytics.costs import ZERO_COST

    gross, turnover, leverage = _make_series(5, gross_return=0.01, turnover=0.5, leverage=1.5)
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, ZERO_COST)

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
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)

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
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(gross, turnover, leverage, ZERO_COST)

    assert net_returns.equals(gross)
    assert cost_totals["total_expense_ratio_annualized"] == 0.0


def _make_long_short_series(n: int, long: float, short: float):
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series([0.0] * n, index=dates)
    turnover = pd.Series([0.0] * n, index=dates)
    leverage = pd.Series([long + short] * n, index=dates)
    long_exposure = pd.Series([long] * n, index=dates)
    short_exposure = pd.Series([short] * n, index=dates)
    return gross, turnover, leverage, long_exposure, short_exposure


def test_short_exposure_fully_collateralized_by_matching_long_draws_nothing():
    # 60% long, 50% short: with a 1.02 collateral_haircut, fully covering 0.5 short exposure
    # needs long >= 0.5 * 1.02^2 (~0.520) once the haircut is applied symmetrically to both the
    # requirement and the posted collateral -- 0.6 clears that with room to spare -> no draw.
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(5, long=0.6, short=0.5)
    cm = CostModel(
        mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=0.0,
        financing_base_rate=0.0, financing_spread=0.0,
    )
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp
    )
    assert (revolver_draw == 0).all()
    assert cost_totals["total_financing"] == 0.0


def test_short_exposure_beyond_available_collateral_draws_revolver():
    # 20% long, 100% short: the long book can't cover collateral for that much short exposure
    # -- the shortfall must draw the revolver, unlike the no-short-exposure baseline.
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(5, long=0.2, short=1.0)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=0.0)
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp
    )
    # required = 1.0 * 1.02 = 1.02; available = min(0.2, 1.0) / 1.02 = 0.196...; shortfall > 0
    expected_shortfall = 1.0 * cm.collateral_haircut - (0.2 / cm.collateral_haircut)
    assert revolver_draw.iloc[0] == pytest.approx(cm.aum * expected_shortfall)
    assert cost_totals["total_financing"] > 0


def test_short_borrow_fee_accrues_on_short_exposure_regardless_of_collateral():
    # Fully collateralized (no financing draw) but short_borrow_bps should still charge a fee
    # on the short exposure itself -- it's the stock-loan fee, not a collateral-shortfall cost.
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(252, long=0.6, short=0.5)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=50.0,
                    financing_base_rate=0.0, financing_spread=0.0)
    net_returns, nav, revolver_draw, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp
    )
    assert cost_totals["total_financing"] == 0.0
    assert cost_totals["total_short_borrow"] > 0
    # roughly short_exposure * short_borrow_bps over a year
    assert cost_totals["short_borrow_expense_ratio_annualized"] == pytest.approx(0.5 * 50.0 / 10_000, abs=0.001)


def test_no_short_exposure_matches_pre_short_collateral_behavior():
    # Omitting long_exposure/short_exposure entirely (back-compat path) must reproduce the
    # exact pre-feature financing math: leverage treated as all-long.
    gross, turnover, leverage = _make_series(10, gross_return=0.0, turnover=0.0, leverage=2.0)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0)
    without_split = apply_cost_model(gross, turnover, leverage, cm)
    with_split = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=leverage, short_exposure=pd.Series(0.0, index=leverage.index)
    )
    assert without_split[3]["total_financing"] == pytest.approx(with_split[3]["total_financing"])
    assert without_split[2].equals(with_split[2])  # revolver_draw series identical


def test_reg_t_mode_credits_short_sale_proceeds_institutional_mode_does_not():
    # 20% long / 100% short: under real Reg T rules, a short sale's proceeds (100% of its value)
    # are already held by the broker and self-fund most of the requirement -- only the
    # "additional margin" on top (reg_t_initial_margin_short - 1.0 = 50%) needs the account's own
    # equity, and here the 80% of NAV not tied up in the small long position easily covers that
    # 50% (of the $1.0 short = 50% of NAV), so reg_t mode needs ZERO external financing.
    # Institutional/repo mode has no such self-funding-by-proceeds concept -- the *entire*
    # collateral_haircut-adjusted collateral must come from the fund's own assets -- so it still
    # shows a real, large shortfall for the same exposure. This is a genuine economic difference
    # between the two conventions (see CostModel's module docstring), not a bug in either: Reg T
    # margin is meaningfully more capital-efficient for a short than repo-style collateral.
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(5, long=0.2, short=1.0)
    institutional = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=0.0)
    reg_t = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=0.0,
                       margin_mode="reg_t")

    _, _, institutional_draw, _, _ = apply_cost_model(
        gross, turnover, leverage, institutional, long_exposure=long_exp, short_exposure=short_exp
    )
    _, _, reg_t_draw, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, reg_t, long_exposure=long_exp, short_exposure=short_exp
    )

    assert reg_t_draw.iloc[0] == pytest.approx(0.0)
    assert cost_totals["reg_t_initial_violation_days"] == 0
    assert institutional_draw.iloc[0] > 0


def test_reg_t_mode_still_needs_financing_when_short_exceeds_spare_equity():
    # 10% long / 300% short: the 50%-additional-margin short requirement (1.5 * 0.5 = 1.5x NAV)
    # is far larger than the 90% of NAV not tied up in the long (0.9), so reg_t mode should show
    # a real, correctly-sized shortfall -- confirms the fix isn't just "always zero for shorts."
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(5, long=0.1, short=3.0)
    reg_t = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=0.0,
                       margin_mode="reg_t")

    _, _, reg_t_draw, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, reg_t, long_exposure=long_exp, short_exposure=short_exp
    )

    spare_equity = 1.0 - min(0.1, 1.0)
    short_required = 3.0 * (reg_t.reg_t_initial_margin_short - 1.0)
    expected_shortfall = short_required - spare_equity
    assert reg_t_draw.iloc[0] == pytest.approx(reg_t.aum * expected_shortfall)
    assert cost_totals["reg_t_initial_violation_days"] == 5


def test_reg_t_initial_violation_flags_leverage_beyond_2x():
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    gross, turnover, leverage = _make_series(5, gross_return=0.0, turnover=0.0, leverage=2.5)
    _, _, _, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)
    assert cost_totals["reg_t_initial_violation_days"] == 5

    gross, turnover, leverage = _make_series(5, gross_return=0.0, turnover=0.0, leverage=1.5)
    _, _, _, cost_totals, _ = apply_cost_model(gross, turnover, leverage, cm)
    assert cost_totals["reg_t_initial_violation_days"] == 0


def test_reg_t_maintenance_call_flags_combined_requirement_over_nav():
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(5, long=3.0, short=1.5)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)
    # 3.0*0.25 + 1.5*0.30 = 1.2 > 1.0 -> maintenance call every day
    _, _, _, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp
    )
    assert cost_totals["reg_t_maintenance_call_days"] == 5


def test_institutional_mode_is_unaffected_by_reg_t_fields_existing():
    # Regression guard: adding margin_mode/reg_t_* fields must not change default behavior.
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(10, long=0.6, short=0.5)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=0.0)
    assert cm.margin_mode == "institutional"
    _, _, revolver_draw, cost_totals, _ = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp
    )
    assert (revolver_draw == 0).all()
    assert cost_totals["reg_t_initial_violation_days"] == 0
    assert cost_totals["reg_t_maintenance_call_days"] == 0


def test_effective_short_borrow_bps_empty_overrides_returns_empty_series():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    weights_history = pd.DataFrame({"AAA": [0.3, 0.3, 0.3], "BBB": [-0.5, -0.5, -0.5]}, index=dates)
    cm = CostModel()  # no overrides configured -- the default
    result = effective_short_borrow_bps(weights_history, cm)
    assert result.empty


def test_effective_short_borrow_bps_blends_overrides_by_short_exposure():
    dates = pd.date_range("2024-01-01", periods=2, freq="B")
    # AAA short 0.2, BBB short 0.6 (hard to borrow at 200bps), CCC long only (irrelevant).
    weights_history = pd.DataFrame(
        {"AAA": [-0.2, -0.2], "BBB": [-0.6, -0.6], "CCC": [0.5, 0.5]}, index=dates
    )
    cm = CostModel(short_borrow_bps=30.0, short_borrow_bps_overrides={"BBB": 200.0})
    result = effective_short_borrow_bps(weights_history, cm)
    # weighted average: (0.2*30 + 0.6*200) / 0.8 = 157.5
    expected = (0.2 * 30.0 + 0.6 * 200.0) / 0.8
    assert result.iloc[0] == pytest.approx(expected)


def test_effective_short_borrow_bps_defaults_flat_rate_on_a_no_short_day():
    dates = pd.date_range("2024-01-01", periods=1, freq="B")
    weights_history = pd.DataFrame({"AAA": [0.5]}, index=dates)  # long only, no shorts
    cm = CostModel(short_borrow_bps=30.0, short_borrow_bps_overrides={"AAA": 200.0})
    result = effective_short_borrow_bps(weights_history, cm)
    assert result.iloc[0] == pytest.approx(30.0)


def test_apply_cost_model_uses_per_security_short_borrow_rate():
    gross, turnover, leverage, long_exp, short_exp = _make_long_short_series(252, long=0.0, short=0.6)
    dates = gross.index
    # Blend of a hard-to-borrow name (400bps) and a general-collateral name (30bps), weighted
    # 0.5/0.1 -- matches the 0.6 short_exp used above.
    weights_history = pd.DataFrame(
        {"HTB": [-0.5] * len(dates), "GC": [-0.1] * len(dates)}, index=dates
    )
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=30.0,
                    short_borrow_bps_overrides={"HTB": 400.0},
                    financing_base_rate=0.0, financing_spread=0.0)
    borrow_series = effective_short_borrow_bps(weights_history, cm)

    flat_result = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp
    )
    per_security_result = apply_cost_model(
        gross, turnover, leverage, cm, long_exposure=long_exp, short_exposure=short_exp,
        short_borrow_bps_series=borrow_series,
    )
    # The blended rate (0.5*400 + 0.1*30)/0.6 ~= 338.3bps is far above the flat 30bps default --
    # per-security pricing must charge substantially more.
    assert per_security_result[3]["total_short_borrow"] > flat_result[3]["total_short_borrow"] * 5
