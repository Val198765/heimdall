import pandas as pd
import pytest

from app.analytics.costs import CostModel
from app.engine.backtest import BacktestResult
from app.engine.margin_ledger import compute_margin_ledger
from app.engine.sleeves import blend_sleeve_margin_ledgers


def _flat_series(n: int, value: float):
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.Series([value] * n, index=dates)


def test_no_leverage_never_draws_margin_debit_or_revolver():
    n = 10
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.001, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(1.0, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=False)

    assert (result.ledger["margin_debit_balance"] == 0).all()
    assert (result.ledger["revolver_balance"] == 0).all()
    assert result.cost_totals["margin_call_days"] == 0
    assert result.cost_totals["forced_liquidation_days"] == 0


def test_dollar_neutral_book_reports_correct_escrow_and_margin_required_dollars():
    """A fully Reg T-compliant 0.5x long / 0.5x short dollar-neutral book (the L/S low-vol
    strategy's shape): no breach, so day_long/day_short == target, and the new dollar fields
    should match the hand-computed Reg T formulas exactly on day one (prev_nav == aum)."""
    n = 1
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(0.5, index=dates)
    short_exp = pd.Series(0.5, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0, aum=10_000_000.0)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=False)
    row = result.ledger.iloc[0]
    aum = cm.aum

    assert result.cost_totals["margin_call_days"] == 0
    assert row["escrowed_short_proceeds"] == pytest.approx(0.5 * aum)
    # (0.5*0.50 [long initial] + 0.5*0.50 [short's "additional margin" only, 1.50-1.0]) * aum
    assert row["initial_margin_required"] == pytest.approx((0.25 + 0.25) * aum)
    # (0.5*0.25 [long maintenance] + 0.5*0.30 [short maintenance]) * aum
    assert row["maintenance_margin_required"] == pytest.approx((0.125 + 0.15) * aum)
    # No revolver/margin debit needed -- own long equity covers the short's additional margin.
    assert row["margin_debit_balance"] == pytest.approx(0.0)
    assert row["buying_power"] == pytest.approx(aum)


def test_no_revolver_maintenance_breach_forces_liquidation():
    # 3.0x long, 0x short: 3.0*0.25 = 0.75 <= 1.0 -- NOT a breach on its own with default 25%
    # maintenance. Push leverage high enough (5.0x) that 5.0*0.25 = 1.25 > 1.0 -- a real breach.
    n = 5
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(5.0, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=False)

    assert result.cost_totals["margin_call_days"] == n
    assert result.cost_totals["forced_liquidation_days"] == n
    assert result.cost_totals["total_liquidated_value"] > 0
    # Liquidated down to the maintenance-compliant level: long*0.25 <= 1.0 -> long <= 4.0
    assert (result.effective_long_exposure <= 4.0 + 1e-6).all()
    assert (result.effective_long_exposure < 5.0).all()


def test_revolver_absorbs_breach_without_liquidating():
    n = 5
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(5.0, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.05, financing_spread=0.0, use_historical_financing_rate=False)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=True)

    assert result.cost_totals["forced_liquidation_days"] == 0
    # Full target exposure is kept -- no liquidation -- because the revolver funds the shortfall.
    assert result.effective_long_exposure.tolist() == pytest.approx([5.0] * n)
    assert result.cost_totals["ending_revolver_balance"] > 0
    assert result.cost_totals["revolver_draw_events"] >= 1


def test_revolver_pays_down_when_exposure_drops_and_cash_is_available():
    dates = pd.date_range("2024-01-01", periods=4, freq="B")
    gross = pd.Series([0.0, 0.0, 0.0, 0.0], index=dates)
    turnover = pd.Series(0.0, index=dates)
    # High leverage for 2 days (draws the revolver), then drops to fully-paid (no leverage) for
    # the rest -- the revolver balance should come back down as exposure (and the financing need)
    # drops, since freed-up capital becomes available free cash to sweep the balance with.
    long_exp = pd.Series([5.0, 5.0, 1.0, 1.0], index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.05, financing_spread=0.0, use_historical_financing_rate=False)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=True)

    balances = result.ledger["revolver_balance"]
    assert balances.iloc[1] > 0
    assert balances.iloc[-1] < balances.iloc[1]
    paydown_events = [e for e in result.events if e["type"] == "revolver_paydown"]
    assert len(paydown_events) >= 1


def test_interest_accrues_daily_on_outstanding_revolver_balance():
    dates = pd.date_range("2024-01-01", periods=5, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    # Constant high leverage -- the revolver balance should stay outstanding and interest should
    # accrue every single day it's outstanding, not just once.
    long_exp = pd.Series(5.0, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.05, financing_spread=0.0, use_historical_financing_rate=False)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=True)

    interest = result.ledger["interest_accrued"]
    # Every day past the first has a positive interest charge on the outstanding balance.
    assert (interest.iloc[1:] > 0).all()
    assert result.cost_totals["total_interest_accrued"] == pytest.approx(float(interest.sum()))
    # Net returns should be strictly negative every day financing is outstanding (zero gross
    # return, positive cost).
    assert (result.net_returns < 0).all()


def test_free_cash_floor_is_respected_via_revolver_top_up():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    # Fully invested (1.0x, no margin) but a 10% cash-floor policy still requires topping up
    # free cash via the revolver since there's no slack left after being fully invested.
    long_exp = pd.Series(1.0, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(
        gross, turnover, long_exp, short_exp, cm, allow_revolver=True, min_cash_pct=0.10
    )
    free_cash_frac = result.ledger["free_cash"] / result.ledger["nav"]
    assert (free_cash_frac >= 0.10 - 1e-6).all()


def test_free_cash_floor_forces_liquidation_when_no_revolver():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(1.0, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(
        gross, turnover, long_exp, short_exp, cm, allow_revolver=False, min_cash_pct=0.10
    )
    free_cash_frac = result.ledger["free_cash"] / result.ledger["nav"]
    assert (free_cash_frac >= 0.10 - 1e-6).all()
    assert (result.effective_long_exposure < 1.0).all()
    assert result.cost_totals["forced_liquidation_days"] > 0


def test_dollar_neutral_book_within_reg_t_needs_no_financing():
    """Regression test for the short-side financing bug: a 0.5x long / 0.5x short dollar-neutral
    book is well within Reg T's real initial-margin requirement (0.5*0.50 + 0.5*0.50 = 0.50 <=
    1.0, using the correct "additional margin only" short rate) and should draw zero margin
    debit -- the buggy formula (treating the full 150% short requirement as needing external
    financing) previously computed a large nonzero margin_debit_balance here."""
    n = 5
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(0.5, index=dates)
    short_exp = pd.Series(0.5, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=False)

    assert (result.ledger["margin_debit_balance"] == 0).all()
    assert result.cost_totals["reg_t_initial_violation_days"] == 0
    assert result.cost_totals["margin_call_days"] == 0
    assert result.cost_totals["forced_liquidation_days"] == 0


def test_short_collateral_ledger_column_reflects_full_reg_t_requirement():
    """`short_collateral` in the ledger output is the full 150% Reg T requirement (for reporting
    -- see the ledger's own column semantics), even though only the 50% additional-margin
    portion needs financing (see `_financing_frac`'s docstring) -- this must not regress."""
    n = 3
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(0.5, index=dates)
    short_exp = pd.Series(0.5, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=False)

    # short_collateral = short_mv * reg_t_initial_margin_short (1.5), independent of financing.
    assert result.ledger["short_collateral"].iloc[0] == pytest.approx(
        result.ledger["short_mv"].iloc[0] * cm.reg_t_initial_margin_short
    )


def test_heavily_short_book_beyond_spare_equity_does_trigger_initial_violation():
    """A book with far more short exposure than the long side can spare equity for should still
    correctly violate Reg T initial margin -- the fix must not make the check permissive for
    every short exposure, only for the (very common) case that was previously mis-flagged."""
    n = 3
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(0.1, index=dates)  # very little spare equity
    short_exp = pd.Series(3.0, index=dates)  # heavily short
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0)

    result = compute_margin_ledger(gross, turnover, long_exp, short_exp, cm, allow_revolver=False)

    # 0.1*0.50 + 3.0*0.50 = 1.55 > 1.0 -- a genuine Reg T initial-margin violation.
    assert result.cost_totals["reg_t_initial_violation_days"] == n


def test_institutional_mode_still_uses_vectorized_path_unaffected():
    # Regression guard: margin_mode="institutional" must never touch the day-by-day ledger --
    # apply_cost_model's dispatch only triggers on "reg_t".
    from app.engine.backtest import apply_cost_model

    n = 10
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    leverage = pd.Series(2.0, index=dates)
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0)
    assert cm.margin_mode == "institutional"

    net_returns, nav, revolver_draw, cost_totals, ledger_extra = apply_cost_model(
        gross, turnover, leverage, cm
    )
    assert ledger_extra == {}
    # Institutional mode's cost_totals dict has no margin-call/liquidation concept at all
    # (there's no regulatory ceiling to violate) -- absent, not zeroed.
    assert "margin_call_days" not in cost_totals
    assert cost_totals["reg_t_initial_violation_days"] == 0


def test_apply_cost_model_reg_t_dispatch_matches_direct_ledger_call():
    from app.engine.backtest import apply_cost_model

    n = 5
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    gross = pd.Series(0.0, index=dates)
    turnover = pd.Series(0.0, index=dates)
    long_exp = pd.Series(1.5, index=dates)
    short_exp = pd.Series(0.0, index=dates)
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0, allow_revolver=False)

    net_returns, nav, revolver_draw, cost_totals, ledger_extra = apply_cost_model(
        gross, turnover, long_exp, cm, long_exposure=long_exp, short_exposure=short_exp,
    )
    assert ledger_extra["ledger"] is not None
    assert list(ledger_extra["ledger"].columns) == [
        "long_mv", "short_mv", "short_collateral", "margin_debit_balance",
        "revolver_balance", "free_cash", "interest_accrued",
        "escrowed_short_proceeds", "initial_margin_required",
        "maintenance_margin_required", "buying_power", "nav",
    ]


def _fake_sleeve_result(long_exp, dates) -> BacktestResult:
    return BacktestResult(
        weights_history=pd.DataFrame(),
        portfolio_returns=pd.Series(0.0, index=dates),
        benchmark_returns=pd.Series(0.0, index=dates),
        long_exposure=pd.Series(long_exp, index=dates),
        short_exposure=pd.Series(0.0, index=dates),
    )


def test_fund_level_veto_overrides_sleeve_opt_in():
    # Both sleeves are heavily levered (breach territory); sleeve A opts into the revolver,
    # sleeve B does too -- but the fund-level `allow_revolver=False` must win regardless, so
    # BOTH sleeves get liquidated, not just the one that (individually) opted out.
    dates = pd.date_range("2024-01-01", periods=5, freq="B")
    sleeve_results = {
        "A": _fake_sleeve_result(5.0, dates),
        "B": _fake_sleeve_result(5.0, dates),
    }
    weights = pd.Series({"A": 0.5, "B": 0.5})
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.0, financing_spread=0.0, allow_revolver=False)

    _returns, _long, _short, ledger, events = blend_sleeve_margin_ledgers(
        sleeve_results, weights, {"A": True, "B": True}, cm,
    )
    liquidations = [e for e in events if e["type"] == "forced_liquidation"]
    assert liquidations  # fund-level False forced liquidation despite both sleeves opting in
    assert {e["sleeve"] for e in liquidations} == {"A", "B"}


def test_sleeve_level_opt_out_still_liquidates_that_sleeve_when_fund_allows():
    # Fund allows the revolver; sleeve A opts in (gets funded by the revolver, no liquidation),
    # sleeve B opts out (gets liquidated on its own overage even though the fund-wide switch is
    # on and sleeve A has revolver headroom) -- "revolver can only be used for the parts that
    # allow it."
    dates = pd.date_range("2024-01-01", periods=5, freq="B")
    sleeve_results = {
        "A": _fake_sleeve_result(5.0, dates),
        "B": _fake_sleeve_result(5.0, dates),
    }
    weights = pd.Series({"A": 0.5, "B": 0.5})
    cm = CostModel(margin_mode="reg_t", mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0,
                    financing_base_rate=0.05, financing_spread=0.0, use_historical_financing_rate=False,
                    allow_revolver=True)

    _returns, _long, _short, ledger, events = blend_sleeve_margin_ledgers(
        sleeve_results, weights, {"A": True, "B": False}, cm,
    )
    liquidation_sleeves = {e["sleeve"] for e in events if e["type"] == "forced_liquidation"}
    draw_sleeves = {e["sleeve"] for e in events if e["type"] == "revolver_draw"}
    assert liquidation_sleeves == {"B"}
    assert draw_sleeves == {"A"}
