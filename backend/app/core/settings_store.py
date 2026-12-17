"""Engine configuration: the knobs a client/operator sets once and every backtest/live run
reads from. Persisted to a local JSON file for now — swap for a real DB once multi-user."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from pydantic import BaseModel

from app.analytics.costs import CostModel
from app.analytics.taxes import TaxModel
from app.core.atomic_store import write_text_atomic

SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "settings.json"

# Serializes read-modify-write cycles so two concurrent saves can't lose each other's update.
_lock = threading.Lock()


class EngineSettings(BaseModel):
    rebalance_frequency: str = "daily"  # daily | weekly | monthly
    base_currency: str = "CAD"
    min_cash_pct: float = 0.02
    max_gross_leverage: float = 1.0

    # Accounting engine defaults (the single place UI pages read these from; individual pages
    # no longer expose cost/cash/leverage knobs).
    max_participation_rate: float = 0.03
    adv_window: int = 30
    auction_spread_bps: float = 2.0
    impact_bps: float = 5.0
    commission_per_share: float = 0.005
    min_commission: float = 1.0
    futures_commission_per_contract: float = 2.5
    min_price: float = 1.0
    min_adv_dollars: float = 1_000_000.0
    carry_residual: bool = True
    max_residual_calendar_days: int = 5
    cash_parking_spread: float = 0.0
    fx_spread_bps: float = 5.0
    allow_margin: bool = True
    auto_repay_margin: bool = True
    default_policy_rate: float = 0.0
    policy_rate_symbols: dict[str, str] = {}
    fx_symbols: dict[str, str] = {}
    delisting_grace_sessions: int = 5
    delisting_haircut_bps: float = 1000.0
    short_collateral_ratio: float = 1.02
    cash_sweep_enabled: bool = True
    futures_contract_offset: int = 0
    futures_roll_days_before_expiry: int = 5
    norgate_max_workers: int = 12
    # Flat fallback annual rate used both for Sharpe/Sortino (risk-free rate) and as the
    # financing base rate (SOFR/T-bill proxy) -- the same synced historical short-rate series
    # (`app/core/risk_free_rates.py`, once `scripts/sync_risk_free_rates.py` has run) replaces
    # this single number for both purposes, so there's no reason to keep two separate flat
    # defaults that converge to the same series anyway.
    risk_free_rate: float = 0.0

    # Cost & financing model defaults (see app/analytics/costs.py for the research behind
    # these numbers) — every backtest/portfolio/risk request can override them per-run.
    aum: float = 10_000_000.0
    commission_bps: float = 1.0
    slippage_bps: float = 5.0
    mer_annual: float = 0.01
    financing_spread: float = 0.01
    collateral_haircut: float = 1.02
    short_borrow_bps: float = 30.0
    margin_mode: str = "institutional"  # institutional | reg_t
    reg_t_initial_margin_long: float = 0.50
    reg_t_initial_margin_short: float = 1.50
    reg_t_maintenance_margin_long: float = 0.25
    reg_t_maintenance_margin_short: float = 0.30
    allow_revolver: bool = True  # margin/revolver borrowing permission (accounting + legacy CostModel)

    # US federal tax-lot estimation defaults (see app/analytics/taxes.py) -- mirrors the
    # cost-model pattern above: `tax_enabled=False` reproduces exactly today's behavior (no tax
    # modeling at all) until an operator opts in, same as every other field group here.
    tax_enabled: bool = False
    tax_short_term_rate: float = 0.37
    tax_long_term_rate: float = 0.20
    tax_dividend_rate: float = 0.37
    tax_wash_sale_enabled: bool = True
    tax_additional_rate: float = 0.0

    # In-app Assistant provider (docs/AUDIT_PLAN.md §6.4 Path A): an OpenAI-compatible
    # chat-completions endpoint drives the /assistant loop. Empty values fall back to the
    # HEIMDALL_AGENT_* env vars (app/core/config.py), so these fields are an override layer:
    # the Settings page / update_settings can point the assistant at any provider (OpenAI,
    # local ollama at http://localhost:11434/v1, ...) without touching env files. Stored in
    # the gitignored settings.json like everything else.
    agent_api_key: str = ""
    agent_base_url: str = ""
    agent_model: str = ""


def load_settings() -> EngineSettings:
    if not SETTINGS_PATH.exists():
        return EngineSettings()
    return EngineSettings.model_validate(json.loads(SETTINGS_PATH.read_text()))


def save_settings(settings: EngineSettings) -> None:
    with _lock:
        write_text_atomic(SETTINGS_PATH, settings.model_dump_json(indent=2))


def default_cost_model(settings: EngineSettings) -> CostModel:
    return CostModel(
        aum=settings.aum,
        commission_bps=settings.commission_bps,
        slippage_bps=settings.slippage_bps,
        mer_annual=settings.mer_annual,
        financing_base_rate=settings.risk_free_rate,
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


def default_execution_config(settings: EngineSettings):
    from app.accounting.execution import ExecutionConfig

    return ExecutionConfig(
        max_participation_rate=settings.max_participation_rate,
        adv_window=settings.adv_window,
        auction_spread_bps=settings.auction_spread_bps,
        slippage_bps=settings.slippage_bps,
        impact_bps=settings.impact_bps,
        commission_per_share=settings.commission_per_share,
        min_commission=settings.min_commission,
        commission_bps=settings.commission_bps,
        futures_commission_per_contract=settings.futures_commission_per_contract,
        min_price=settings.min_price,
        min_adv_dollars=settings.min_adv_dollars,
        carry_residual=settings.carry_residual,
        max_residual_calendar_days=settings.max_residual_calendar_days,
    )


def default_simulation_config(settings: EngineSettings):
    from app.accounting.simulator import SimulationConfig

    return SimulationConfig(
        base_currency=settings.base_currency,
        initial_capital=settings.aum,
        execution=default_execution_config(settings),
        cash_parking_spread=settings.cash_parking_spread,
        margin_spread=settings.financing_spread,
        fx_spread_bps=settings.fx_spread_bps,
        allow_margin=settings.allow_margin,
        mer_annual=settings.mer_annual,
        auto_repay_margin=settings.auto_repay_margin,
        default_policy_rate=settings.default_policy_rate,
        delisting_grace_sessions=settings.delisting_grace_sessions,
        delisting_haircut_bps=settings.delisting_haircut_bps,
        short_collateral_ratio=settings.short_collateral_ratio,
        short_borrow_bps=settings.short_borrow_bps,
        cash_sweep_enabled=settings.cash_sweep_enabled,
        allow_revolver=settings.allow_revolver,
        min_cash_pct=settings.min_cash_pct,
    )
