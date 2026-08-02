"""Engine configuration: the knobs a client/operator sets once and every backtest/live run
reads from. Persisted to a local JSON file for now — swap for a real DB once multi-user."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from app.analytics.costs import CostModel
from app.analytics.taxes import TaxModel

SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "settings.json"


class EngineSettings(BaseModel):
    data_source: str = "norgate"
    benchmark_symbol: str = "SPY"
    # Bare index name (the `UniversePicker`/`universe_index` convention used everywhere else —
    # see app/api/universes.py) not the full Norgate watchlist name (e.g. not
    # "S&P 500 Current & Past" — that suffix is appended internally when fetching membership).
    universe_watchlist: str = "S&P 500"
    rebalance_frequency: str = "daily"  # daily | weekly | monthly
    execution_timing: str = "next_close"  # signal on close N -> execute on close N+1
    max_gross_leverage: float = 1.0
    risk_free_rate: float = 0.0
    mode: str = "backtest"  # backtest | paper | live

    # Cost & financing model defaults (see app/analytics/costs.py for the research behind
    # these numbers) — every backtest/portfolio/risk request can override them per-run.
    aum: float = 10_000_000.0
    commission_bps: float = 1.0
    slippage_bps: float = 5.0
    mer_annual: float = 0.01
    financing_base_rate: float = 0.045
    financing_spread: float = 0.01
    collateral_haircut: float = 1.02
    short_borrow_bps: float = 30.0
    margin_mode: str = "institutional"  # institutional | reg_t
    reg_t_initial_margin_long: float = 0.50
    reg_t_initial_margin_short: float = 1.50
    reg_t_maintenance_margin_long: float = 0.25
    reg_t_maintenance_margin_short: float = 0.30
    allow_revolver: bool = False  # fund-level revolver switch -- see CostModel.allow_revolver

    # US federal tax-lot estimation defaults (see app/analytics/taxes.py) -- mirrors the
    # cost-model pattern above: `tax_enabled=False` reproduces exactly today's behavior (no tax
    # modeling at all) until an operator opts in, same as every other field group here.
    tax_enabled: bool = False
    tax_short_term_rate: float = 0.37
    tax_long_term_rate: float = 0.20
    tax_dividend_rate: float = 0.20
    tax_wash_sale_enabled: bool = True
    tax_additional_rate: float = 0.0


def load_settings() -> EngineSettings:
    if not SETTINGS_PATH.exists():
        return EngineSettings()
    return EngineSettings.model_validate(json.loads(SETTINGS_PATH.read_text()))


def save_settings(settings: EngineSettings) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(settings.model_dump_json(indent=2))


def default_cost_model(settings: EngineSettings) -> CostModel:
    return CostModel(
        aum=settings.aum,
        commission_bps=settings.commission_bps,
        slippage_bps=settings.slippage_bps,
        mer_annual=settings.mer_annual,
        financing_base_rate=settings.financing_base_rate,
        financing_spread=settings.financing_spread,
        collateral_haircut=settings.collateral_haircut,
        short_borrow_bps=settings.short_borrow_bps,
        margin_mode=settings.margin_mode,
        reg_t_initial_margin_long=settings.reg_t_initial_margin_long,
        reg_t_initial_margin_short=settings.reg_t_initial_margin_short,
        reg_t_maintenance_margin_long=settings.reg_t_maintenance_margin_long,
        reg_t_maintenance_margin_short=settings.reg_t_maintenance_margin_short,
        allow_revolver=settings.allow_revolver,
    )


def default_tax_model(settings: EngineSettings) -> TaxModel:
    return TaxModel(
        enabled=settings.tax_enabled,
        short_term_rate=settings.tax_short_term_rate,
        long_term_rate=settings.tax_long_term_rate,
        dividend_rate=settings.tax_dividend_rate,
        wash_sale_enabled=settings.tax_wash_sale_enabled,
        additional_rate=settings.tax_additional_rate,
    )
