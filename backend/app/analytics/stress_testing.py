"""Parametric stress testing / scenario analysis.

Answers a different question than a backtest: a backtest tells you what *did* happen to a
strategy over a chosen window; a stress test tells you what *would* happen to *today's* book
under a scenario that may not appear in that window at all (see docs/FUTURE_IDEAS.md#1).

This account's cached Norgate history only goes back to ~2024-07-25 (see docs/DATA.md), so we
cannot literally replay 2008 or 2020 price paths from the local cache. Every scenario here is
therefore parametric -- a shock applied to the current allocation's risk factors (net exposure,
the shrinkage covariance, financing) -- rather than a historical-path replay. Literal
historical-scenario replay is a second mode worth adding if/when deeper price history becomes
available, not built here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
from scipy import stats

ScenarioKind = Literal["equity_shock", "vol_spike", "rate_shock"]


@dataclass(frozen=True)
class StressScenario:
    """One shock definition.

    - `equity_shock`: `magnitude` is a fractional price move applied to the portfolio's net
      exposure (sum of sleeve weights) -- e.g. -0.30 for a flat 30% equity drawdown.
    - `vol_spike`: `magnitude` is a target *annualized* portfolio volatility (e.g. 0.40) the
      current shrinkage covariance is rescaled to match, before re-pricing 1-day parametric VaR.
    - `rate_shock`: `magnitude` is a flat change in the annual financing rate (e.g. 0.01 for
      +100bp), applied to whatever fraction of NAV is currently financed on margin
      (`max(gross_leverage - 1, 0)`).
    """

    name: str
    kind: ScenarioKind
    magnitude: float


def built_in_scenarios() -> list[StressScenario]:
    return [
        StressScenario("Rate +100bp", "rate_shock", 0.01),
        StressScenario("Equity -20%", "equity_shock", -0.20),
        StressScenario("Equity -30%", "equity_shock", -0.30),
        StressScenario("Vol spike to 40%", "vol_spike", 0.40),
    ]


def apply_scenario(
    weights: pd.Series,
    covariance: pd.DataFrame,
    scenario: StressScenario,
    gross_leverage: float = 1.0,
    confidence: float = 0.95,
) -> dict:
    """Projects the P&L impact of `scenario` on the current allocation. Returns a fraction of
    NAV (negative = loss) plus a short human-readable detail string -- the same convention as
    every other ex-ante figure in this codebase (see analytics/ex_ante.py)."""
    names = list(weights.index)
    w = weights.reindex(names).fillna(0.0).to_numpy()

    if scenario.kind == "equity_shock":
        net_exposure = float(w.sum())
        projected_loss = scenario.magnitude * net_exposure
        detail = (
            f"{scenario.magnitude * 100:.0f}% flat equity move applied to net exposure "
            f"({net_exposure * 100:.0f}% of NAV)."
        )
        return {"projected_loss_pct": projected_loss, "detail": detail}

    if scenario.kind == "vol_spike":
        cov = covariance.reindex(index=names, columns=names).fillna(0.0).to_numpy()
        current_variance = float(w @ cov @ w)
        current_vol_annualized = float(np.sqrt(max(current_variance, 0.0)) * np.sqrt(252))
        if current_vol_annualized <= 0:
            return {"projected_loss_pct": 0.0, "detail": "Zero current volatility -- no scaling possible."}
        scale = scenario.magnitude / current_vol_annualized
        shocked_daily_vol = float(np.sqrt(max(current_variance, 0.0))) * scale
        z = float(stats.norm.ppf(confidence))
        projected_loss = -z * shocked_daily_vol
        detail = (
            f"Covariance rescaled so annualized portfolio vol goes from "
            f"{current_vol_annualized * 100:.1f}% to {scenario.magnitude * 100:.0f}%; figure is "
            f"the resulting {confidence * 100:.0f}% 1-day parametric VaR."
        )
        return {"projected_loss_pct": projected_loss, "detail": detail}

    if scenario.kind == "rate_shock":
        financed_fraction = max(gross_leverage - 1.0, 0.0)
        projected_loss = -scenario.magnitude * financed_fraction
        detail = (
            f"{scenario.magnitude * 10000:.0f}bp rate rise applied to the "
            f"{financed_fraction * 100:.0f}% of NAV currently financed on margin (annualized "
            f"financing-cost drag)."
        )
        return {"projected_loss_pct": projected_loss, "detail": detail}

    raise ValueError(f"Unknown scenario kind: {scenario.kind}")


def run_stress_tests(
    weights: pd.Series,
    covariance: pd.DataFrame,
    gross_leverage: float = 1.0,
    scenarios: list[StressScenario] | None = None,
) -> list[dict]:
    scenarios = scenarios if scenarios is not None else built_in_scenarios()
    results = []
    for scenario in scenarios:
        outcome = apply_scenario(weights, covariance, scenario, gross_leverage=gross_leverage)
        results.append(
            {
                "scenario": scenario.name,
                "kind": scenario.kind,
                "magnitude": scenario.magnitude,
                **outcome,
            }
        )
    return results
