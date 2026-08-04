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
- `dividend_rate` (37%): **documented simplification** -- qualified vs. non-qualified dividend
  treatment is not distinguished (qualified dividends get the long-term capital-gains rate,
  non-qualified are taxed as ordinary income; telling them apart requires tracking a 60-day
  holding-period test around each ex-dividend date, not implemented here). All dividend income
  is taxed at the flat `dividend_rate`. The default is the *ordinary-income* rate (37%), not
  the qualified rate: under high-turnover trading most dividends fail the qualified-dividend
  holding test, so 20% on everything would *understate* tax -- the opposite of this module's
  worst-case posture. An operator modeling a long-holding, largely-qualified book can lower it.
- `additional_rate` (0.0 default): a catch-all the caller sets for state/local tax or the NIIT --
  this project does not model all 50 states' rules (or Canadian/other jurisdictions -- see
  `docs/FUTURE_IDEAS.md`), same spirit as `CostModel` not modeling every broker's house margin
  requirements.
- `wash_sale_enabled` (True): when on, `engine/tax_lots.py::TaxLotTracker.apply_wash_sale_rule`
  flags losses followed by a same-symbol repurchase within 30 days and this module excludes them
  from loss-netting -- see that module's docstring for its own documented simplifications
  (FIFO-only lot consumption, no basis carry-forward onto the replacement lot).

**This is a tax-estimation model, not a tax return.** Gains/losses are netted *per calendar
year* (short-term among themselves, long-term among themselves -- real IRS netting order -- then
a net loss in one bucket offsets a net gain in the other within the same year), so a strategy
that is +$1M in one year and -$1M in the next does not net across years to zero: the gain year
pays tax, the loss year pays none. There is **no prior-year loss carryforward** (a net-loss year's
loss is simply not applied anywhere), no AMT, no NIIT thresholds, and no state-specific rule.
Tax is computed as a single end-of-period charge against final NAV -- the annual payment drag
(taxes paid each year reduce that year's compounding base) is not modeled.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.engine.tax_lots import RealizedGain


class TaxModel(BaseModel):
    enabled: bool = False
    short_term_rate: float = 0.37
    long_term_rate: float = 0.20
    dividend_rate: float = 0.37
    """Flat rate applied to all dividend income -- does not distinguish qualified vs.
    non-qualified dividends. Defaults to the ordinary-income rate (conservative: high-turnover
    books fail the qualified-dividend holding test); lower it to ~0.20 for a long-holding book.
    See module docstring."""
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
    """Nets gains/losses *per calendar year*: short-term among themselves and long-term among
    themselves first (real IRS netting order), excluding any `wash_sale_disallowed` loss from
    netting when `tax_model.wash_sale_enabled` (the tracker only ever sets that flag when
    wash-sale checking was requested). Within each year, a net loss remaining in one term bucket
    then offsets a net gain in the other -- e.g. a net short-term loss reduces a net long-term
    gain dollar-for-dollar -- before tax is computed on whatever net gain remains in each
    bucket. Years do NOT net against each other (a loss year's loss is simply not carried
    anywhere, matching the module's no-carryforward disclosure); each year's tax is summed.
    Dividend income is taxed once at `dividend_rate` on its total (dividends are always
    positive income, so year-allocation doesn't change the rate applied)."""
    short_term_rate = tax_model.short_term_rate + tax_model.additional_rate
    long_term_rate = tax_model.long_term_rate + tax_model.additional_rate
    dividend_rate = tax_model.dividend_rate + tax_model.additional_rate

    wash_sale_disallowed_total = 0.0
    by_year: dict[int | None, list[RealizedGain]] = {}
    for rg in realized_gains:
        if tax_model.wash_sale_enabled and rg.wash_sale_disallowed:
            wash_sale_disallowed_total += rg.disallowed_amount
            continue
        if rg.close_date is None:
            year = None  # id-less records (tests) net into a single lump bucket, like before
        elif isinstance(rg.close_date, str):
            year = int(rg.close_date[:4])
        else:
            year = rg.close_date.year
        by_year.setdefault(year, []).append(rg)

    short_term_net = 0.0
    long_term_net = 0.0
    tax_owed = 0.0
    tax_by_year: dict[str, float] = {}
    for year, gains in by_year.items():
        st = sum(g.gain for g in gains if g.term == "short")
        lt = sum(g.gain for g in gains if g.term == "long")
        short_term_net += st
        long_term_net += lt

        # Cross-bucket netting *within this year*: a net loss in one term offsets a net gain in
        # the other. A year that nets to a loss simply pays no tax -- no carryforward.
        taxable_short_term, taxable_long_term = st, lt
        if st < 0 and lt > 0:
            offset = min(-st, lt)
            taxable_short_term += offset
            taxable_long_term -= offset
        elif lt < 0 and st > 0:
            offset = min(-lt, st)
            taxable_long_term += offset
            taxable_short_term -= offset

        year_tax = (
            max(taxable_short_term, 0.0) * short_term_rate
            + max(taxable_long_term, 0.0) * long_term_rate
        )
        tax_by_year[str(year)] = year_tax
        tax_owed += year_tax

    tax_owed += max(dividend_income, 0.0) * dividend_rate

    after_tax_nav = ending_nav - tax_owed
    after_tax_return = (after_tax_nav / starting_aum - 1.0) if starting_aum else None

    return {
        "realized_short_term_gain": short_term_net,
        "realized_long_term_gain": long_term_net,
        "wash_sale_disallowed_total": wash_sale_disallowed_total,
        "dividend_income": dividend_income,
        "tax_owed": tax_owed,
        "tax_by_year": tax_by_year,
        "after_tax_nav": after_tax_nav,
        "after_tax_return": after_tax_return,
    }
