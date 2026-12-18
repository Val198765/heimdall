"""Formatting helpers shared by charts, tables and narrative copy."""

from __future__ import annotations

import math
from xml.sax.saxutils import escape

import numpy as np

COST_LABELS = {
    "commissions": "Commissions",
    "slippage": "Spread / slippage / market impact",
    "trading_costs": "Trading costs",
    "interest_income": "Cash and parked-cash interest income",
    "interest_expense": "Margin / financing interest expense",
    "fx_pnl": "FX translation and conversion P&L",
    "fx_gain": "FX gain",
    "fx_loss": "FX loss",
    "dividends": "Dividend income",
    "dividend_expense": "Short dividend expense",
    "short_borrow_expense": "Short borrow fees",
    "realized_gain": "Realized gain / loss",
    "unrealized_gain": "Unrealized gain / loss",
    "futures_mtm": "Futures variation margin (MTM)",
    "mer": "Management expense ratio (MER)",
}

REJECTION_LABELS = {
    "not_index_member": "Not in PIT index on execution date",
    "below_min_price": "Price below minimum threshold",
    "below_min_adv_dollars": "Trailing ADV below minimum dollars",
    "no_price": "No price available on execution date",
    "no_bar_on_date": "No price bar on execution date",
    "incomplete_bar": "Incomplete price / volume bar",
    "no_valid_price": "Invalid or non-positive price",
    "no_volume": "No volume on execution date",
    "no_adv": "No trailing ADV observations",
    "below_volume_cap": "ADV cap below one tradable share / contract",
    "residual_expired": "Residual order expired before completion",
    "unknown_instrument": "Instrument metadata unavailable",
    "continuous_futures_not_tradable": "Continuous futures alias is signal-only",
    "invalid_contract_notional": "Invalid futures contract notional",
    "missing_contract_bar": "Missing futures contract bar",
}

EVENT_LABELS = {
    "dividend": "Dividends",
    "short_dividend_paid": "Short dividends paid",
    "split": "Splits",
    "short_sale": "Short sales",
    "short_cover": "Short covers",
    "short_borrow_accrual": "Short borrow accruals",
    "short_collateral_pledge": "Short collateral pledged",
    "short_collateral_release": "Short collateral released",
    "futures_roll": "Futures rolls",
    "futures_roll_skipped": "Futures rolls skipped",
    "futures_settlement": "Futures settlements",
    "futures_margin_posting": "Futures margin postings",
    "futures_margin_release": "Futures margin releases",
    "futures_margin_transfer": "Futures margin transfers",
    "futures_margin_vm_draw": "Futures margin used for VM",
    "delisting_liquidation": "Delisting liquidations",
    "index_removal_exit": "Index-removal exits",
    "cash_sweep": "Cash sweeps",
    "cash_sweep_disinvest": "Parked-cash disinvestments",
    "cash_parking_interest": "Parking interest accruals",
    "margin_borrow": "Revolver / margin draws",
    "margin_repayment": "Revolver repayments",
    "margin_interest": "Margin interest accruals",
    "cash_buffer_topup": "Cash-buffer top-ups",
    "cash_buffer_shortfall": "Cash-buffer shortfalls",
    "fx_conversion": "FX conversions",
    "fx_revaluation": "FX revaluations",
}


def esc(value) -> str:
    return escape(str(value))


def is_num(value) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        f = float(value)
        return not (math.isnan(f) or math.isinf(f))
    except (TypeError, ValueError):
        return False


def safe_float(value) -> float | None:
    if not is_num(value):
        return None
    return float(value)


def fmt_num(value, digits: int = 2, dash: str = "—") -> str:
    v = safe_float(value)
    if v is None:
        return dash
    return f"{v:,.{digits}f}"


def fmt_int(value, dash: str = "—") -> str:
    v = safe_float(value)
    if v is None:
        return dash
    return f"{v:,.0f}"


def fmt_pct(value, digits: int = 1, dash: str = "—", signed: bool = False) -> str:
    v = safe_float(value)
    if v is None:
        return dash
    if signed:
        return f"{v * 100:+,.{digits}f}%"
    return f"{v * 100:.{digits}f}%"


def fmt_signed_pct(value, digits: int = 1, dash: str = "—") -> str:
    return fmt_pct(value, digits=digits, dash=dash, signed=True)


def fmt_ratio(value, digits: int = 2, dash: str = "—") -> str:
    v = safe_float(value)
    if v is None:
        return dash
    return f"{v:,.{digits}f}"


def fmt_bps(value, digits: int = 1, dash: str = "—") -> str:
    v = safe_float(value)
    if v is None:
        return dash
    return f"{v * 10_000:,.{digits}f} bps"


def currency_prefix(ccy: str | None) -> str:
    code = str(ccy or "").upper()
    if code == "CAD":
        return "C$"
    if code == "USD":
        return "US$"
    if code == "EUR":
        return "€"
    if code == "GBP":
        return "£"
    return f"{code} " if code else "$"


def fmt_money(value, ccy: str | None = None, digits: int = 0, compact: bool = False, dash: str = "—") -> str:
    v = safe_float(value)
    if v is None:
        return dash
    prefix = currency_prefix(ccy)
    sign = "-" if v < 0 else ""
    a = abs(v)
    if compact:
        for unit, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
            if a >= scale:
                return f"{sign}{prefix}{a / scale:,.2f}{unit}".replace(".00", "")
        return f"{sign}{prefix}{a:,.0f}"
    return f"{sign}{prefix}{a:,.{digits}f}"


def fmt_compact(value, digits: int = 1, dash: str = "—") -> str:
    v = safe_float(value)
    if v is None:
        return dash
    a = abs(v)
    sign = "-" if v < 0 else ""
    for unit, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if a >= scale:
            return f"{sign}{a / scale:,.{digits}f}{unit}"
    return f"{sign}{a:,.0f}"


def fmt_date_label(value, fmt: str = "%d %b %Y") -> str:
    if value is None:
        return "—"
    try:
        return value.strftime(fmt)
    except Exception:
        return str(value)


def clean_text(value, dash: str = "—") -> str:
    if value is None:
        return dash
    if isinstance(value, (float, np.floating)) and (math.isnan(float(value)) or math.isinf(float(value))):
        return dash
    s = str(value).strip()
    return s if s else dash


def label_for_cost(key: str) -> str:
    return COST_LABELS.get(str(key), str(key).replace("_", " ").capitalize())


def label_for_event(key: str) -> str:
    return EVENT_LABELS.get(str(key), str(key).replace("_", " ").capitalize())


def label_for_rejection(key: str) -> str:
    return REJECTION_LABELS.get(str(key), str(key).replace("_", " ").capitalize())
