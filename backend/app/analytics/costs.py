"""Institutional cost/financing model applied on top of a strategy's gross returns.

Defaults are grounded in real market convention, not invented:
- `collateral_haircut` (1.02 = 102%): the standard US equity securities-lending margin and
  the Canadian mutual fund regulatory minimum for repo collateral (Finadium; Federal Reserve
  FEDS Notes, "Proportionate margining for repo transactions", 2025-02-21).
- `financing_base_rate`/`financing_spread` (4.5% + 1.0%): SOFR-referenced portfolio/margin
  financing is typically priced as SOFR + a spread; institutional all-in rates run roughly
  5-7% (Stockstead "SBLOC Rates 2026"; LPL "SBLOC Pricing"). `financing_base_rate` is only the
  fallback flat rate used when the historical Norgate `%3MTCM` short-rate series hasn't been
  synced (`scripts/sync_risk_free_rates.py`) -- once synced, `app/engine/backtest.py::apply_cost_model`
  charges each backtest day's actual historical rate instead, so a decades-long backtest isn't
  charged one flat 2026-era rate for financing drawn back in, say, the 2008 near-zero era.
- `commission_bps`/`slippage_bps`: commissions are the small, roughly-fixed part of
  transaction costs; slippage is the larger, liquidity-dependent part — both modeled as a
  simple bps-of-turnover charge (BSIC "Transaction Cost Modelling"; QuantStart).
- `short_borrow_bps` (30bps/year): the stock-loan fee a short seller pays to borrow shares to
  sell short -- 30bps is a typical "general collateral" easy-to-borrow rate for liquid large-cap
  names. `short_borrow_bps_overrides` lets specific hard-to-borrow names be priced individually
  (this codebase has no live per-symbol borrow-rate data feed -- no stock-loan data provider is
  integrated -- so this is a user-supplied override map, not a synced data source; still the
  right escape hatch for modeling a known-expensive-to-borrow name, e.g. a heavily shorted small
  cap or a recent IPO, rather than pretending every short costs the same as SPY).

Short-selling collateral (see `engine/backtest.py::apply_cost_model`): a short position
requires posting `collateral_haircut` x its market value as collateral to the stock lender,
funded first from this fund's own long exposure (up to 1.0x NAV -- the portion actually owned
outright, not itself bought on margin) discounted by the same `collateral_haircut` symmetrically
(assets posted as collateral aren't worth their full face value to a lender either), and only
the residual shortfall draws the revolver -- same financing rate as long-side margin, so
running short without enough collateral on hand costs exactly as much as running long on margin
without enough cash. This is deliberately a *pooled* collateral model (all of the fund's own
long exposure counts as one pool, no priority order between individual positions) rather than a
per-position waterfall, since financing cost only depends on the net shortfall either way.

TER (total expense ratio) is genuinely inconsistently defined across the industry — this
project defines it explicitly as MER + realized trading expense ratio + realized financing
expense ratio + realized short-borrow expense ratio, all annualized as a % of average NAV.
Documented rather than assumed.

**This is a cost-estimation model for backtest P&L, not a compliance/margin-call engine.**
Two genuinely different things get modeled here and it's worth being explicit about which is
which:
- `collateral_haircut` (102%, `margin_mode="institutional"`, the default) is a **stock-loan /
  repo collateralization ratio** -- what a securities lender wants posted against shares it
  lends you, priced purely to estimate financing cost. It is *not* a regulatory margin
  requirement. The "98%" vs "102%" numbers some users expect to see are the same haircut, not
  two rules: `available_collateral = owned_long / 1.02 ~= owned_long * 0.9804` -- the lender's
  rule "post 102% of collateral value" flips, from the collateral-poster's side, to "every $1 of
  stock only backs ~$0.98 of borrowing capacity." One number, two framings.
- `margin_mode="reg_t"` implements FINRA/Reg T's actual static regulatory percentages (see
  `reg_t_initial_margin_long/short`, `reg_t_maintenance_margin_long/short` below) instead of the
  repo-market number. It is still **not** real portfolio margining -- the SEC/FINRA-approved
  institutional standard, based on the OCC's TIMS methodology, computes margin via a
  scenario-based stress test (worst-case loss across ~10-15 defined market/vol scenarios), not a
  static per-leg formula. It is also **not** a margin-call/liquidation engine: `reg_t` mode
  *flags* days that would violate Reg T's initial-margin ceiling or FINRA Rule 4210's
  maintenance minimums (`reg_t_initial_violation`, `reg_t_maintenance_call` in
  `apply_cost_model`'s output) but never blocks a trade, forces a position change, or simulates
  a liquidation -- it prices/reports, it doesn't enforce.
- Real broker house margin requirements are typically *stricter* than either Reg T or FINRA's
  regulatory minimums -- those are floors, not what a prime broker actually charges. Neither
  `margin_mode` should be read as "if the model allows it, a real broker would too." IBKR in
  particular margins in real time (not once at end-of-day) and can auto-liquidate intraday the
  moment a maintenance breach occurs -- `reg_t_maintenance_call` here is an end-of-day/daily-bar
  diagnostic and is structurally slower than that.
- `reg_t_initial_violation`/`reg_t_maintenance_call` only see `long_exposure`/`short_exposure`
  against `NAV` -- they have no concept of *how* NAV got there. Reg T restricts credit a broker
  extends against securities already in the account; it does not restrict the source of cash a
  customer deposits as equity. A fund can legally draw an external revolver (a bank line of
  credit, separate from the brokerage relationship) and deposit that cash as brokerage equity,
  which raises Reg T buying power accordingly -- fully compliant at the account level, even
  though fund-wide leverage (broker margin debit + the external revolver draw) now exceeds the
  nominal ceiling these flags check against. Modeling that distinction (equity that is itself
  financed, vs. true unencumbered capital) is not implemented.
- Canadian (CIRO) margin rules are not modeled by either mode as of this writing.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel


class CostModel(BaseModel):
    """A pydantic model (not a plain dataclass) so it can be used directly as a FastAPI
    request/response field — every backtest/portfolio/risk endpoint accepts an optional
    `cost_model` override of this shape, falling back to Settings' defaults when omitted."""

    aum: float = 10_000_000.0
    commission_bps: float = 1.0
    slippage_bps: float = 5.0
    mer_annual: float = 0.01
    financing_base_rate: float = 0.045
    financing_spread: float = 0.01
    collateral_haircut: float = 1.02
    short_borrow_bps: float = 30.0
    short_borrow_bps_overrides: dict[str, float] = {}
    """Per-symbol short-borrow rate (bps/year), overriding `short_borrow_bps` for specific
    names -- see `effective_short_borrow_bps`. Empty (the default) reproduces exactly today's
    flat-rate behavior for every symbol."""
    use_historical_financing_rate: bool = True
    """When True (the default), `apply_cost_model` charges each day's actual historical
    Norgate `%3MTCM` short rate instead of the flat `financing_base_rate` -- see the module
    docstring.
    `ZERO_COST` sets this False so a "no cost" backtest is actually zero-cost regardless of
    whether the historical series has been synced."""

    margin_mode: Literal["institutional", "reg_t"] = "institutional"
    """"institutional" (the default) prices short-sale collateral using `collateral_haircut`,
    the stock-loan/repo convention -- byte-identical to this model's behavior before `reg_t`
    mode existed. "reg_t" instead prices financing/collateral using the
    `reg_t_initial_margin_*`/`reg_t_maintenance_margin_*` percentages below and reports Reg T
    /FINRA 4210 compliance-diagnostic flags -- see the module docstring for exactly what that
    does and does not model."""
    reg_t_initial_margin_long: float = 0.50
    """Reg T initial margin on a long position bought on margin: 50% of the position's market
    value must be the account's own equity. `reg_t`-mode's implied leverage ceiling is
    `1 / reg_t_initial_margin_long` (2.0x NAV)."""
    reg_t_initial_margin_short: float = 1.50
    """Reg T initial margin on a short sale: 150% of the position's market value -- 100% is
    automatically covered by the sale proceeds themselves, the other 50% is additional margin
    the account must supply from its own equity. Not the same number as `collateral_haircut`
    (a stock-loan collateral ratio) -- see the module docstring."""
    reg_t_maintenance_margin_long: float = 0.25
    """FINRA Rule 4210 maintenance margin minimum for a long position: account equity must stay
    >= 25% of the position's market value, or it's subject to a margin call."""
    reg_t_maintenance_margin_short: float = 0.30
    """FINRA Rule 4210 maintenance margin minimum for a short position: account equity must
    stay >= 30% of the position's market value, or it's subject to a margin call."""

    allow_revolver: bool = False
    """Fund-level switch for an external revolving credit line used to fund financing needs
    beyond what standard Reg T broker margin can support. Default `False`: Reg T's actual
    enforcement behavior is the compliant default (a maintenance breach with no revolver
    triggers a real margin call and forced liquidation in `engine/margin_ledger.py`), and the
    revolver is opt-in leverage a fund chooses to draw on instead. Only takes effect in
    `margin_mode="reg_t"` -- "institutional" mode has no maintenance ceiling to breach in the
    first place. When blending sleeves, this is a hard override: `False` here disables the
    revolver for every sleeve regardless of each sleeve's own `SleeveInput.allow_revolver`;
    `True` only enables it for sleeves that also opt in -- see `engine/sleeves.py`."""

    @property
    def trading_cost_bps(self) -> float:
        return self.commission_bps + self.slippage_bps


ZERO_COST = CostModel(
    commission_bps=0.0,
    slippage_bps=0.0,
    mer_annual=0.0,
    financing_base_rate=0.0,
    financing_spread=0.0,
    collateral_haircut=1.0,
    short_borrow_bps=0.0,
    use_historical_financing_rate=False,
)


def effective_short_borrow_bps(weights_history: pd.DataFrame, cost_model: CostModel) -> pd.Series:
    """Per-day short-exposure-weighted average borrow rate (bps/year), blending
    `cost_model.short_borrow_bps_overrides` against the flat `cost_model.short_borrow_bps`
    default for any shorted symbol without an override.

    `weights_history` is a (date x symbol) signed-weight frame (the book's actual net position
    per symbol per day -- `BacktestResult.weights_history` for a single strategy,
    `engine/sleeves.py::blended_weights_history` for a multi-sleeve blend). Only negative
    entries (short positions) contribute; a day with no short exposure at all reports the flat
    `short_borrow_bps` (irrelevant either way, since `apply_cost_model` multiplies this rate by
    that day's `short_exposure`, which is zero).

    Passing an empty `weights_history` (e.g. a caller that doesn't track per-symbol weights)
    returns an empty Series -- `apply_cost_model` falls back to the flat rate in that case, same
    as when `short_borrow_bps_overrides` itself is empty (the default, byte-identical to
    behavior before this function existed)."""
    if weights_history.empty or not cost_model.short_borrow_bps_overrides:
        return pd.Series(dtype=float)

    shorts = weights_history.clip(upper=0.0).abs()
    rates = pd.Series(
        {symbol: cost_model.short_borrow_bps_overrides.get(symbol, cost_model.short_borrow_bps)
         for symbol in shorts.columns}
    )
    weighted_rate_sum = shorts.mul(rates, axis=1).sum(axis=1)
    total_short = shorts.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        blended = weighted_rate_sum / total_short
    return blended.where(total_short > 0, cost_model.short_borrow_bps)
