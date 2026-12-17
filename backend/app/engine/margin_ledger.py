"""Day-by-day Reg T margin ledger: long/short market value, short-sale collateral (escrow),
margin debit balance, a persistent revolver balance, free cash, and forced-liquidation /
margin-call events.

Only engaged for `CostModel.margin_mode == "reg_t"` -- "institutional" mode keeps the original
stateless vectorized cost calculation in `engine/backtest.py::apply_cost_model` unchanged, since
it prices stock-loan/repo collateral, not a regulatory margin ceiling, and has no defined
maintenance floor to enforce or liquidate against.

This is a deliberate reversal of the vectorization `apply_cost_model` documents for the
"institutional" path: forced liquidation changes a day's *realized* return (not just its cost),
and a persistent revolver balance that can't always be paid down needs day-to-day memory --
both require a real day-by-day walk rather than one vectorized pandas expression.

Revolver eligibility hierarchy (enforced by the caller, not here): a fund-level "no revolver"
setting always overrides a sleeve's own opt-in; a fund-level "yes" only takes effect for sleeves
that also opt in. This module just takes the already-resolved `allow_revolver` bool for whatever
book (single strategy or one sleeve) it's walking.

No-revolver path: when the daily FINRA Rule 4210 maintenance check fails, this simulates a real
margin call -- exposure is forcibly scaled down to the maintenance-compliant level for that day
(and that day's realized return is scaled down with it, on the approximation that liquidated
capital sits in cash rather than being redeployed elsewhere the same day) -- and a
`forced_liquidation` event is recorded. Revolver path: the same shortfall instead draws on a
persistent revolver balance, which is paid back down automatically as excess free cash allows,
with daily interest charged on whatever balance is outstanding.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from app.analytics.costs import CostModel
from app.core.risk_free_rates import effective_risk_free_rate


@dataclass
class MarginLedgerResult:
    net_returns: pd.Series
    nav: pd.Series
    financing_draw: pd.Series  # margin_debit_balance + revolver_balance, dollars -- back-compat name for the old `revolver_draw`
    effective_long_exposure: pd.Series  # post-liquidation, fraction of prior NAV
    effective_short_exposure: pd.Series
    effective_gross_returns: pd.Series  # gross_returns scaled by that day's liquidation factor, pre-cost
    ledger: pd.DataFrame  # long_mv, short_mv, short_collateral, margin_debit_balance, revolver_balance,
    # free_cash, interest_accrued, escrowed_short_proceeds, initial_margin_required,
    # maintenance_margin_required, buying_power, nav
    events: list[dict]
    cost_totals: dict


def _financing_frac(
    long_exp: float, short_exp: float, collateral_ratio: float, long_draw_multiplier: float
) -> tuple[float, float, float]:
    """(financing_frac, short_required_frac, owned_long_frac) for one day's exposure.

    `collateral_ratio` here is always `CostModel.reg_t_initial_margin_short` (this module only
    ever runs in `margin_mode="reg_t"` -- see the module docstring) -- e.g. 1.50, meaning a short
    sale's *total* Reg T requirement is 150% of its market value. Critically, 100% of that is
    self-funded by the sale proceeds the broker already holds in the account; only the
    remaining `collateral_ratio - 1.0` (the "50% additional margin" `CostModel`'s own docstring
    describes) has to come from the account's own equity. `short_required` below is therefore
    that *additional-margin-only* fraction, not the full `collateral_ratio` -- treating the full
    150% as needing equity/financing (as an earlier version of this function did, copied from
    the "institutional" collateral-pool model in `engine/backtest.py::apply_cost_model`, where
    the full posted-collateral amount genuinely does need to come from the fund's own assets)
    overstated Reg T financing need for any short exposure, producing a materially wrong
    `margin_debit_balance`/financing cost and a `reg_t_initial_violation_days` diagnostic that
    fired on nearly every day of an ordinary, fully-Reg-T-compliant dollar-neutral book.

    `owned_long` (the cash-funded, i.e. not-bought-on-margin, portion of the long book) is the
    only "spare" equity available to cover that additional short margin without external
    financing -- equity already committed to owning the long isn't free to double as short
    margin too."""
    long_excess = max(long_exp - 1.0, 0.0)
    owned_long = min(long_exp, 1.0)
    spare_equity = max(1.0 - owned_long, 0.0)
    short_required = short_exp * max(collateral_ratio - 1.0, 0.0)
    short_shortfall = max(short_required - spare_equity, 0.0)
    financing_frac = long_excess * long_draw_multiplier + short_shortfall
    return financing_frac, short_required, owned_long


def _free_cash_frac(long_exp: float, short_required: float, financing_frac: float) -> float:
    """Fraction of NAV left as uninvested cash: 1.0 minus whatever equity is committed to owning
    the paid-for portion of longs and posting collateral for shorts, where `financing_frac` is
    exactly the portion of that commitment *not* covered by the fund's own equity (see
    `_financing_frac`) -- i.e. equity actually tied up = long_exp + short_required - financing_frac."""
    return max(0.0, 1.0 - long_exp - short_required + financing_frac)


def _maintenance_ok(long_exp: float, short_exp: float, maint_long: float, maint_short: float) -> bool:
    return (long_exp * maint_long + short_exp * maint_short) <= 1.0 + 1e-12


def _max_compliant_scalar(
    long_exp: float,
    short_exp: float,
    *,
    collateral_ratio: float,
    long_draw_multiplier: float,
    maint_long: float,
    maint_short: float,
    min_cash_pct: float,
) -> float:
    """Largest scalar s in [0, 1] such that scaling (long_exp, short_exp) by s satisfies both
    the FINRA 4210 maintenance requirement and the fund's own free-cash floor. Both constraints
    get looser as s shrinks (less exposure -> lower maintenance requirement -> more free cash),
    so a simple bisection on s is safe -- it avoids hand-deriving a closed form through the
    long_excess/short_shortfall clipping breakpoints in `_financing_frac`."""

    def compliant(s: float) -> bool:
        long_scaled, short_scaled = long_exp * s, short_exp * s
        if not _maintenance_ok(long_scaled, short_scaled, maint_long, maint_short):
            return False
        financing_frac, short_required, _ = _financing_frac(
            long_scaled, short_scaled, collateral_ratio, long_draw_multiplier
        )
        return _free_cash_frac(long_scaled, short_required, financing_frac) >= min_cash_pct - 1e-9

    if compliant(1.0):
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if compliant(mid):
            lo = mid
        else:
            hi = mid
    return lo


def compute_margin_ledger(
    gross_returns: pd.Series,
    turnover: pd.Series,
    long_exposure: pd.Series,
    short_exposure: pd.Series,
    cm: CostModel,
    *,
    allow_revolver: bool,
    min_cash_pct: float = 0.0,
    short_borrow_bps_series: pd.Series | None = None,
    aum: float | None = None,
) -> MarginLedgerResult:
    """Walks NAV forward day by day under Reg T rules, tracking a real ledger instead of
    recomputing a stateless draw fraction every day. `aum` defaults to `cm.aum`; a caller
    blending several sleeves passes each sleeve's own capital allocation in dollars so each
    sleeve's ledger is meaningful in isolation before the blend sums the dollar buckets back
    into one fund-level total (see `engine/sleeves.py::blend_sleeves`)."""
    dates = gross_returns.index
    turnover = turnover.reindex(dates).fillna(0.0)
    long_exposure = long_exposure.reindex(dates).fillna(0.0)
    short_exposure = short_exposure.reindex(dates).fillna(0.0)
    start_aum = aum if aum is not None else cm.aum

    collateral_ratio = cm.reg_t_initial_margin_short
    long_draw_multiplier = 1.0
    maint_long = cm.reg_t_maintenance_margin_long
    maint_short = cm.reg_t_maintenance_margin_short

    if cm.use_historical_financing_rate:
        base_rate = effective_risk_free_rate(cm.financing_base_rate)
    else:
        base_rate = cm.financing_base_rate
    if isinstance(base_rate, pd.Series):
        base_rate_daily = base_rate.reindex(dates, method="ffill").fillna(cm.financing_base_rate)
    else:
        base_rate_daily = pd.Series(base_rate, index=dates)
    financing_rate_daily = base_rate_daily + cm.financing_spread

    if short_borrow_bps_series is not None and not short_borrow_bps_series.empty:
        borrow_bps_daily = short_borrow_bps_series.reindex(dates).fillna(cm.short_borrow_bps)
    else:
        borrow_bps_daily = pd.Series(cm.short_borrow_bps, index=dates)

    n = len(dates)
    eff_long = [0.0] * n
    eff_short = [0.0] * n
    eff_gross_vals = [0.0] * n
    net_returns_vals = [0.0] * n
    nav_vals = [0.0] * n
    financing_draw_vals = [0.0] * n
    long_mv_vals = [0.0] * n
    short_mv_vals = [0.0] * n
    short_collateral_vals = [0.0] * n
    margin_debit_vals = [0.0] * n
    revolver_vals = [0.0] * n
    free_cash_vals = [0.0] * n
    interest_vals = [0.0] * n
    escrowed_short_proceeds_vals = [0.0] * n
    initial_margin_required_vals = [0.0] * n
    maintenance_margin_required_vals = [0.0] * n
    buying_power_vals = [0.0] * n
    commission_vals = [0.0] * n
    slippage_vals = [0.0] * n
    short_borrow_vals = [0.0] * n
    mer_vals = [0.0] * n

    events: list[dict] = []
    reg_t_initial_violation_days = 0
    reg_t_maintenance_call_days = 0
    forced_liquidation_days = 0
    total_liquidated_value = 0.0

    prev_nav = start_aum
    prev_revolver = 0.0
    for i, t in enumerate(dates):
        target_long = float(long_exposure.iloc[i])
        target_short = float(short_exposure.iloc[i])

        # Initial-margin diagnostic -- unaffected by revolver/liquidation (Reg T's initial
        # margin governs new credit extension at trade time, not ongoing maintenance). Same
        # aggregate-rate-vs-equity shape as `_maintenance_ok` below, but with initial-margin
        # rates: `reg_t_initial_margin_long` (0.50) directly against long exposure, and only the
        # "additional margin" portion of the short rate (`reg_t_initial_margin_short - 1.0`,
        # e.g. 0.50) against short exposure -- the other 100% of the short's requirement is
        # self-funded by sale proceeds already held in the account, not a further equity draw
        # (see `_financing_frac`'s docstring for the reasoning and the bug this replaced).
        initial_short_rate = max(cm.reg_t_initial_margin_short - 1.0, 0.0)
        if target_long * cm.reg_t_initial_margin_long + target_short * initial_short_rate > 1.0 + 1e-12:
            reg_t_initial_violation_days += 1

        scalar_broker = _max_compliant_scalar(
            target_long, target_short,
            collateral_ratio=collateral_ratio, long_draw_multiplier=long_draw_multiplier,
            maint_long=maint_long, maint_short=maint_short, min_cash_pct=min_cash_pct,
        )
        full_financing_frac, full_short_required, _ = _financing_frac(
            target_long, target_short, collateral_ratio, long_draw_multiplier
        )
        full_free_cash_frac = _free_cash_frac(target_long, full_short_required, full_financing_frac)
        breach = scalar_broker < 1.0 - 1e-9

        if breach:
            reg_t_maintenance_call_days += 1

        if breach and allow_revolver:
            day_long, day_short, scalar = target_long, target_short, 1.0
            broker_long, broker_short = target_long * scalar_broker, target_short * scalar_broker
            broker_financing_frac, _, _ = _financing_frac(
                broker_long, broker_short, collateral_ratio, long_draw_multiplier
            )
            revolver_for_exposure = max(0.0, full_financing_frac - broker_financing_frac)
            revolver_for_cash_buffer = max(0.0, min_cash_pct - full_free_cash_frac)
            target_draw_frac = revolver_for_exposure + revolver_for_cash_buffer
            margin_debit_frac = broker_financing_frac
            day_free_cash_frac = full_free_cash_frac + revolver_for_cash_buffer
            events.append({
                "date": t, "type": "margin_call", "absorbed_by_revolver": True,
                "shortfall_dollars": revolver_for_exposure * prev_nav,
            })
        elif breach:
            scalar = scalar_broker
            day_long, day_short = target_long * scalar, target_short * scalar
            margin_debit_frac, day_short_required, _ = _financing_frac(
                day_long, day_short, collateral_ratio, long_draw_multiplier
            )
            target_draw_frac = 0.0
            day_free_cash_frac = _free_cash_frac(day_long, day_short_required, margin_debit_frac)
            liquidated_dollars = (1.0 - scalar) * (target_long + target_short) * prev_nav
            forced_liquidation_days += 1
            total_liquidated_value += liquidated_dollars
            events.append({"date": t, "type": "margin_call", "absorbed_by_revolver": False})
            events.append({
                "date": t, "type": "forced_liquidation",
                "scalar": scalar, "reduced_fraction": 1.0 - scalar,
                "liquidated_dollars": liquidated_dollars,
            })
        else:
            day_long, day_short, scalar = target_long, target_short, 1.0
            margin_debit_frac = full_financing_frac
            target_draw_frac = 0.0
            day_free_cash_frac = full_free_cash_frac

        # `target_draw_frac` is exactly today's Reg T-consistent revolver need (0 whenever
        # today's target exposure no longer requires it, whether because exposure itself dropped
        # or because standard broker margin alone now covers it) -- moving the balance straight
        # to that target, in either direction, is correct without any extra "is there free cash"
        # gating: a drop in financing need is *by construction* capital freed up by delevering
        # (today's lower target exposure implies the excess position was sold), so it's always
        # available to pay the revolver down, not contingent on the separately-computed
        # `free_cash` bucket (which reflects a different, point-in-time snapshot and would
        # otherwise leave a paid-down-in-substance balance stranded on the books).
        target_draw_dollars = (target_draw_frac * prev_nav) if allow_revolver else 0.0
        if target_draw_dollars > prev_revolver + 1e-9:
            events.append({"date": t, "type": "revolver_draw", "amount": target_draw_dollars - prev_revolver})
        elif target_draw_dollars < prev_revolver - 1e-9:
            events.append({"date": t, "type": "revolver_paydown", "amount": prev_revolver - target_draw_dollars})
        new_revolver = target_draw_dollars

        margin_debit_dollars = margin_debit_frac * prev_nav
        combined_financing_frac = margin_debit_frac + (new_revolver / prev_nav if prev_nav else 0.0)

        commission_frac = turnover.iloc[i] * (cm.commission_bps / 10_000)
        slippage_frac = turnover.iloc[i] * (cm.slippage_bps / 10_000)
        interest_frac = combined_financing_frac * financing_rate_daily.iloc[i] / 252
        short_borrow_frac = day_short * (borrow_bps_daily.iloc[i] / 10_000) / 252
        mer_frac = cm.mer_annual / 252
        total_cost_frac = commission_frac + slippage_frac + interest_frac + short_borrow_frac + mer_frac

        day_gross_return = float(gross_returns.iloc[i]) * scalar
        net_return = day_gross_return - total_cost_frac
        nav = prev_nav * (1.0 + net_return)

        eff_long[i] = day_long
        eff_short[i] = day_short
        eff_gross_vals[i] = day_gross_return
        net_returns_vals[i] = net_return
        nav_vals[i] = nav
        financing_draw_vals[i] = margin_debit_dollars + new_revolver
        long_mv_vals[i] = day_long * prev_nav
        short_mv_vals[i] = day_short * prev_nav
        short_collateral_vals[i] = day_short * collateral_ratio * prev_nav
        margin_debit_vals[i] = margin_debit_dollars
        revolver_vals[i] = new_revolver
        free_cash_vals[i] = day_free_cash_frac * prev_nav
        interest_vals[i] = interest_frac * prev_nav
        # Additive reporting fields only -- none of these feed back into the cost/liquidation
        # math above, they just name dollar quantities that were already implicit fractions.
        escrowed_short_proceeds_vals[i] = day_short * prev_nav  # 100% of short MV, self-funding
        # per `_financing_frac`'s docstring; not itself redeployable into buying longs.
        initial_short_rate_i = max(cm.reg_t_initial_margin_short - 1.0, 0.0)
        initial_margin_required_vals[i] = (
            target_long * cm.reg_t_initial_margin_long + target_short * initial_short_rate_i
        ) * prev_nav  # dollar version of the violation check above -- pre-liquidation target exposure.
        maintenance_margin_required_vals[i] = (
            day_long * maint_long + day_short * maint_short
        ) * prev_nav  # dollar version of `_maintenance_ok` -- post-liquidation actual exposure.
        buying_power_vals[i] = prev_nav - margin_debit_dollars
        commission_vals[i] = commission_frac * prev_nav
        slippage_vals[i] = slippage_frac * prev_nav
        short_borrow_vals[i] = short_borrow_frac * prev_nav
        mer_vals[i] = mer_frac * prev_nav

        prev_nav = nav
        prev_revolver = new_revolver

    net_returns = pd.Series(net_returns_vals, index=dates)
    nav_series = pd.Series(nav_vals, index=dates)
    financing_draw = pd.Series(financing_draw_vals, index=dates)

    ledger = pd.DataFrame({
        "long_mv": long_mv_vals,
        "short_mv": short_mv_vals,
        "short_collateral": short_collateral_vals,
        "margin_debit_balance": margin_debit_vals,
        "revolver_balance": revolver_vals,
        "free_cash": free_cash_vals,
        "interest_accrued": interest_vals,
        "escrowed_short_proceeds": escrowed_short_proceeds_vals,
        "initial_margin_required": initial_margin_required_vals,
        "maintenance_margin_required": maintenance_margin_required_vals,
        "buying_power": buying_power_vals,
        "nav": nav_vals,
    }, index=dates)

    n_years = max(len(dates) / 252, 1e-9)
    avg_nav = nav_series.mean() if len(nav_series) else start_aum
    total_interest = float(ledger["interest_accrued"].sum())
    total_commission = float(sum(commission_vals))
    total_slippage = float(sum(slippage_vals))
    total_short_borrow = float(sum(short_borrow_vals))
    total_mer = float(sum(mer_vals))
    revolver_draw_events = sum(1 for e in events if e["type"] == "revolver_draw")
    revolver_paydown_events = sum(1 for e in events if e["type"] == "revolver_paydown")
    margin_call_days = sum(1 for e in events if e["type"] == "margin_call")

    trading_expense_ratio = (total_commission + total_slippage) / avg_nav / n_years if avg_nav else 0.0
    financing_expense_ratio = total_interest / avg_nav / n_years if avg_nav else 0.0
    short_borrow_expense_ratio = total_short_borrow / avg_nav / n_years if avg_nav else 0.0
    mer_realized_annualized = total_mer / avg_nav / n_years if avg_nav else 0.0

    cost_totals_extra = {
        "total_commission": total_commission,
        "total_slippage": total_slippage,
        "total_financing": total_interest,
        "total_short_borrow": total_short_borrow,
        "total_mer": total_mer,
        "trading_expense_ratio_annualized": trading_expense_ratio,
        "financing_expense_ratio_annualized": financing_expense_ratio,
        "short_borrow_expense_ratio_annualized": short_borrow_expense_ratio,
        "mer_realized_annualized": mer_realized_annualized,
        "total_expense_ratio_annualized": (
            trading_expense_ratio + financing_expense_ratio + short_borrow_expense_ratio + mer_realized_annualized
        ),
        "total_interest_accrued": total_interest,
        "reg_t_initial_violation_days": reg_t_initial_violation_days,
        "reg_t_maintenance_call_days": reg_t_maintenance_call_days,
        "margin_call_days": margin_call_days,
        "forced_liquidation_days": forced_liquidation_days,
        "total_liquidated_value": total_liquidated_value,
        "revolver_draw_events": revolver_draw_events,
        "revolver_paydown_events": revolver_paydown_events,
        "ending_revolver_balance": float(revolver_vals[-1]) if n else 0.0,
        "ending_margin_debit_balance": float(margin_debit_vals[-1]) if n else 0.0,
    }

    return MarginLedgerResult(
        net_returns=net_returns,
        nav=nav_series,
        financing_draw=financing_draw,
        effective_long_exposure=pd.Series(eff_long, index=dates),
        effective_short_exposure=pd.Series(eff_short, index=dates),
        effective_gross_returns=pd.Series(eff_gross_vals, index=dates),
        ledger=ledger,
        events=events,
        cost_totals=cost_totals_extra,
    )
