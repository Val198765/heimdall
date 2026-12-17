"""Per-strategy settings overrides declared in strategy code.

A strategy can override the global Settings **for its own run only** by declaring either a
literal `STRATEGY_SETTINGS = {...}` dict or individual top-level uppercase constants::

    STRATEGY_SETTINGS = {
        "max_gross_leverage": 1.5,
        "min_cash_pct": 0.05,
        "slippage_bps": 8,
        "rebalance_frequency": "monthly",
    }
    # equivalent shorthand:
    MAX_GROSS_LEVERAGE = 1.5
    MIN_CASH_PCT = 0.05

Nothing is persisted to Settings: only the run/request object gets a validated copy with
these fields overlaid.  `WARMUP_DAYS` / `LOOKBACK_DAYS` and `REBALANCE_FREQUENCY` are handled
as timing overrides (max of declared warmup/lookback and the request's buffer).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any


class StrategySettingsError(ValueError):
    pass


# Whitelisted EngineSettings fields a strategy may override (secrets/agent/tax fields excluded).
_ALLOWED_FIELDS = {
    "base_currency",
    "aum",
    "rebalance_frequency",
    "min_cash_pct",
    "max_gross_leverage",
    "max_participation_rate",
    "adv_window",
    "auction_spread_bps",
    "slippage_bps",
    "impact_bps",
    "commission_per_share",
    "min_commission",
    "commission_bps",
    "futures_commission_per_contract",
    "min_price",
    "min_adv_dollars",
    "carry_residual",
    "max_residual_calendar_days",
    "cash_parking_spread",
    "financing_spread",
    "fx_spread_bps",
    "allow_margin",
    "auto_repay_margin",
    "mer_annual",
    "default_policy_rate",
    "policy_rate_symbols",
    "fx_symbols",
    "delisting_grace_sessions",
    "delisting_haircut_bps",
    "norgate_max_workers",
    "short_collateral_ratio",
    "short_borrow_bps",
    "cash_sweep_enabled",
    "futures_contract_offset",
    "futures_roll_days_before_expiry",
}

_ALIASES = {
    "margin_spread": "financing_spread",
    "initial_capital": "aum",
    "capital": "aum",
    "leverage": "max_gross_leverage",
    "gross_leverage": "max_gross_leverage",
    "max_leverage": "max_gross_leverage",
    "min_cash": "min_cash_pct",
    "cash_floor": "min_cash_pct",
    "frequency": "rebalance_frequency",
}

_TIMING_FIELDS = {"warmup_days", "lookback_days"}


@dataclass
class StrategyOverrides:
    settings: dict[str, Any] = field(default_factory=dict)
    warmup_days: int | None = None
    lookback_days: int | None = None
    rebalance_frequency: str | None = None

    def is_empty(self) -> bool:
        return not (self.settings or self.warmup_days or self.lookback_days or self.rebalance_frequency)

    def as_dict(self) -> dict[str, Any]:
        out = dict(self.settings)
        if self.warmup_days is not None:
            out["warmup_days"] = self.warmup_days
        if self.lookback_days is not None:
            out["lookback_days"] = self.lookback_days
        if self.rebalance_frequency is not None:
            out["rebalance_frequency"] = self.rebalance_frequency
        return out


def _normalise_override_dict(raw: dict[str, Any]) -> tuple[dict[str, Any], int | None, int | None, str | None]:
    if not isinstance(raw, dict):
        raise StrategySettingsError("STRATEGY_SETTINGS must be a dict")
    settings: dict[str, Any] = {}
    warmup: int | None = None
    lookback: int | None = None
    freq: str | None = None
    for raw_key, value in raw.items():
        key = str(raw_key).strip().lower()
        key = _ALIASES.get(key, key)
        if key in ("warmup_days", "warmup"):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise StrategySettingsError("warmup_days override must be a non-negative int")
            warmup = value
            continue
        if key == "lookback_days":
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise StrategySettingsError("lookback_days override must be a non-negative int")
            lookback = value
            continue
        if key == "rebalance_frequency":
            if value not in ("daily", "weekly", "monthly"):
                raise StrategySettingsError(
                    "rebalance_frequency override must be daily, weekly or monthly"
                )
            freq = value
            settings["rebalance_frequency"] = value
            continue
        if key not in _ALLOWED_FIELDS:
            raise StrategySettingsError(
                f"unsupported strategy setting override {raw_key!r}; allowed: "
                + ", ".join(sorted(_ALLOWED_FIELDS | _ALIASES.keys()))
            )
        settings[key] = value
    if "base_currency" in settings:
        settings["base_currency"] = str(settings["base_currency"]).upper()
    return settings, warmup, lookback, freq


def parse_strategy_overrides(code: str) -> StrategyOverrides:
    """Extract literal per-strategy overrides from source without executing strategy code."""
    if not code or "STRATEGY_SETTINGS" not in code:
        # still scan top-level constants below if any uppercase allowed names appear
        if not any(k in code.upper() for k in ("MAX_GROSS_LEVERAGE", "MIN_CASH_PCT", "REBALANCE_FREQUENCY", "WARMUP_DAYS")):
            return StrategyOverrides()
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise StrategySettingsError(f"Syntax error in strategy code: {exc}") from exc

    raw: dict[str, Any] = {}
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if node.value is None:
            continue
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        if not names:
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            # e.g. REBALANCE_FREQUENCY might reference something computed; compile_on_rebalance
            # handles those separately, ignore non-literal here.
            continue
        for name in names:
            upper = name.upper()
            lower = name.lower()
            if upper == "STRATEGY_SETTINGS":
                if not isinstance(value, dict):
                    raise StrategySettingsError("STRATEGY_SETTINGS must be a literal dict")
                raw.update(value)
            elif lower in _ALLOWED_FIELDS or lower in _ALIASES or lower in _TIMING_FIELDS or lower == "rebalance_frequency":
                # Top-level uppercase constants like MAX_GROSS_LEVERAGE = 1.2
                if name.isupper():
                    raw.setdefault(lower, value)
    if not raw:
        return StrategyOverrides()
    settings, warmup, lookback, freq = _normalise_override_dict(raw)
    return StrategyOverrides(
        settings=settings,
        warmup_days=warmup,
        lookback_days=lookback,
        rebalance_frequency=freq,
    )


def apply_overrides_to_settings_dict(base: dict[str, Any], overrides: StrategyOverrides) -> dict[str, Any]:
    merged = dict(base)
    merged.update(overrides.settings)
    return merged
