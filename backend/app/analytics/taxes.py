"""US federal capital-gains/dividend tax estimation, applied on top of a whole-share backtest's
realized gains (see `engine/tax_lots.py`) -- follows `costs.py::CostModel`'s shape (a pydantic
model with real-world-grounded defaults and an explicit docstring about what is and isn't
modeled) and, like `CostModel`, is wired as an optional per-request override with a persisted
Settings default (`EngineSettings.tax_*` fields, `settings_store.py::default_tax_model`).
**One difference from `CostModel`'s wiring**: the Settings default only takes effect when
`whole_shares=True` on the request (`api/backtest.py::_run_backtest_internal`) -- tax-lot
tracking requires real share lots, so an operator turning on `tax_enabled` in Settings must not
make every ordinary continuous-weight backtest start raising `BacktestEngine.run`'s
whole-shares-required error; it only activates where it's actually usable, the same scoping
`min_cash_pct`/`max_gross_leverage` already have.

Defaults are the top US federal brackets (2024-2026 law), not an average-investor estimate --
deliberately conservative (the worst case) for a fund-style backtest rather than optimistic:
- `short_term_rate` (37%): short-term capital gains (positions not held past their one-year
  anniversary) are taxed as ordinary income; 37% is the top federal marginal rate.
- `long_term_rate` (20%): long-term capital gains (held past the one-year anniversary) get the
  preferential long-term rate; 20% is the top bracket (plus the 3.8% Net Investment Income Tax
  for high earners is *not* separately modeled here -- folded into `additional_rate` if wanted).
- `dividend_rate` (20%): **documented simplification** -- qualified vs. non-qualified dividend
  treatment is not distinguished (qualified dividends get the long-term capital-gains rate,
  non-qualified are taxed as ordinary income; telling them apart requires tracking a 60-day
  holding-period test around each ex-dividend date, not implemented here). All dividend income
  is taxed at the flat `dividend_rate`, the same kind of flat-rate simplification
  `costs.py::CostModel.short_borrow_bps` already makes for borrow fees.
- `additional_rate` (0.0 default): a catch-all the caller sets for state/local tax or the NIIT --
  this project does not model all 50 states' rules (or Canadian/other jurisdictions -- see
  `docs/FUTURE_IDEAS.md`), same spirit as `CostModel` not modeling every broker's house margin
  requirements.
- `wash_sale_enabled` (True): when on, `engine/tax_lots.py::TaxLotTracker.apply_wash_sale_rule`
  flags losses followed by a same-symbol repurchase within 30 days and this module excludes them
  from loss-netting -- see that module's docstring for its own documented simplifications
  (FIFO-only lot consumption, no basis carry-forward onto the replacement lot).

**This is a tax-estimation model, not a tax return.** It nets short-term gains/losses among
themselves and long-term among themselves (real IRS netting order), then allows a net loss in one
bucket to offset a net gain in the other, before applying the flat rates above -- but it has no
concept of prior-year loss carryforward, AMT, NIIT thresholds, or any state-specific rule.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.engine.tax_lots import RealizedGain


class TaxModel(BaseModel):
    enabled: bool = False
    short_term_rate: float = 0.37
    long_term_rate: float = 0.20
    dividend_rate: float = 0.20
    """Flat rate applied to all dividend income -- does not distinguish qualified vs.
    non-qualified dividends. See module docstring."""
    wash_sale_enabled: bool = True
    additional_rate: float = 0.0
    """Catch-all state/local/NIIT rate the caller supplies -- 0.0 (the default) models federal
    tax only."""


def compute_tax_summary(
    realized_gains: list[RealizedGain],
    dividend_income: float,
    tax_model: TaxModel,
    starting_aum: float,
    ending_nav: float,
) -> dict:
    """Nets short-term gains/losses among themselves and long-term among themselves first (real
    IRS netting order), excluding any `wash_sale_disallowed` loss from netting when
    `tax_model.wash_sale_enabled` (the tracker only ever sets that flag when wash-sale checking
    was requested). A net loss remaining in one term bucket then offsets a net gain in the other
    -- e.g. a net short-term loss reduces a net long-term gain dollar-for-dollar -- before tax is
    computed on whatever net gain remains in each bucket (a net loss overall pays no tax here;
    this model has no loss-carryforward concept to apply it against a future year)."""
    short_term_net = 0.0
    long_term_net = 0.0
    wash_sale_disallowed_total = 0.0

    for rg in realized_gains:
        if tax_model.wash_sale_enabled and rg.wash_sale_disallowed:
            wash_sale_disallowed_total += rg.disallowed_amount
            continue
        if rg.term == "short":
            short_term_net += rg.gain
        else:
            long_term_net += rg.gain

    # Cross-bucket netting: a net loss in one term offsets a net gain in the other.
    taxable_short_term = short_term_net
    taxable_long_term = long_term_net
    if short_term_net < 0 and long_term_net > 0:
        offset = min(-short_term_net, long_term_net)
        taxable_short_term += offset
        taxable_long_term -= offset
    elif long_term_net < 0 and short_term_net > 0:
        offset = min(-long_term_net, short_term_net)
        taxable_long_term += offset
        taxable_short_term -= offset

    short_term_rate = tax_model.short_term_rate + tax_model.additional_rate
    long_term_rate = tax_model.long_term_rate + tax_model.additional_rate
    dividend_rate = tax_model.dividend_rate + tax_model.additional_rate

    tax_owed = (
        max(taxable_short_term, 0.0) * short_term_rate
        + max(taxable_long_term, 0.0) * long_term_rate
        + max(dividend_income, 0.0) * dividend_rate
    )

    after_tax_nav = ending_nav - tax_owed
    after_tax_return = (after_tax_nav / starting_aum - 1.0) if starting_aum else None

    return {
        "realized_short_term_gain": short_term_net,
        "realized_long_term_gain": long_term_net,
        "wash_sale_disallowed_total": wash_sale_disallowed_total,
        "dividend_income": dividend_income,
        "tax_owed": tax_owed,
        "after_tax_nav": after_tax_nav,
        "after_tax_return": after_tax_return,
    }
