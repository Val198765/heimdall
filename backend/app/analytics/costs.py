"""Institutional cost/financing model applied on top of a strategy's gross returns.

Defaults are grounded in real market convention, not invented:
- `collateral_haircut` (1.02 = 102%): the standard US equity securities-lending margin and
  the Canadian mutual fund regulatory minimum for repo collateral (Finadium; Federal Reserve
  FEDS Notes, "Proportionate margining for repo transactions", 2025-02-21).
- `financing_base_rate`/`financing_spread` (4.5% + 1.0%): SOFR-referenced portfolio/margin
  financing is typically priced as SOFR + a spread; institutional all-in rates run roughly
  5-7% (Stockstead "SBLOC Rates 2026"; LPL "SBLOC Pricing").
- `commission_bps`/`slippage_bps`: commissions are the small, roughly-fixed part of
  transaction costs; slippage is the larger, liquidity-dependent part — both modeled as a
  simple bps-of-turnover charge (BSIC "Transaction Cost Modelling"; QuantStart).

TER (total expense ratio) is genuinely inconsistently defined across the industry — this
project defines it explicitly as MER + realized trading expense ratio + realized financing
expense ratio, all annualized as a % of average NAV. Documented rather than assumed.
"""

from __future__ import annotations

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

    @property
    def financing_annual_rate(self) -> float:
        return self.financing_base_rate + self.financing_spread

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
)
