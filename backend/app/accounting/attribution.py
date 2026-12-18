"""Structured P&L attribution and balance-sheet reconciliation mini-report data.

The ledger's income statement and period-end trial balance are the source of truth.  This
module turns them into:

- a complete, ordered attribution of period P&L (income, unrealized/realized gains, costs,
  financing, fees), with signed component amounts that sum to net P&L / retained earnings;
- period-end assets (cash, securities, futures margin, etc.), liabilities and net assets/NAV;
- an equity reconciliation showing contributed capital + retained earnings = NAV, plus an
  explicit balance-sheet check (assets - liabilities - equity).

NAV is net assets / equity: liabilities are already deducted from total assets. Showing total
assets alongside liabilities prevents gross financing from looking like a loss of equity.
"""

from __future__ import annotations

from typing import Any, Mapping

from app.accounting.ledger import account_type

# Canonical lines, in report order.  Accounts are positive-income / positive-expense values in
# `Ledger.income_statement()`, except that FX gain is an income account and FX loss an expense
# account which are netted into a single signed FX P&L line.
INCOME_LINES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("dividends", "Dividend income", ("income:dividend",)),
    ("interest_income", "Interest income", ("income:interest",)),
    ("realized_gain", "Realized gain / (loss)", ("income:realized_gain",)),
    ("unrealized_gain", "Unrealized gain / (loss)", ("income:unrealized_gain",)),
    ("futures_mtm", "Futures variation margin (MTM)", ("income:futures_mtm",)),
)

EXPENSE_LINES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("commissions", "Commissions", ("expense:commission",)),
    ("interest_expense", "Margin / financing interest", ("expense:interest",)),
    ("mer", "Management fee (MER)", ("expense:mer",)),
    ("short_borrow_expense", "Short borrow fees", ("expense:short_borrow",)),
    ("dividend_expense", "Short dividend expense", ("expense:dividend",)),
)

FX_GAIN_ACCOUNT = "income:fx_gain"
FX_LOSS_ACCOUNT = "expense:fx_loss"

_ASSET_LINES: tuple[tuple[str, str], ...] = (
    ("cash_operating", "Cash - operating"),
    ("cash_parked", "Cash - parked (swept)"),
    ("restricted_collateral", "Restricted short collateral"),
    ("securities_long", "Stocks & securities (long)"),
    ("futures_margin", "Futures margin deposit"),
)

_LIABILITY_LINES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("margin_loan", "Margin loan / financing payable", ("liability:margin_loan",)),
    ("short_borrow_payable", "Short borrow payable", ("liability:short_borrow_payable",)),
    ("short_security", "Short securities obligation", ("liability:short_security",)),
)


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _pct(amount: float, avg_nav: float | None) -> float | None:
    if avg_nav is None or avg_nav <= 0:
        return None
    return amount / avg_nav


def _component(
    key: str,
    label: str,
    kind: str,
    amount: float,
    avg_nav: float | None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "kind": kind,
        "amount": float(amount),
        "pct_avg_nav": _pct(float(amount), avg_nav),
    }


def _build_components(
    income_statement: Mapping[str, float],
    avg_nav: float | None,
) -> list[dict[str, Any]]:
    """Build ordered signed P&L components from an income-statement account map.

    `income_statement` follows the ledger convention: income account values are positive
    income (credits), expense account values are positive expense (debits).  Expense
    components are emitted with a negative sign (P&L contribution) so the full list sums to
    net P&L.
    """
    used: set[str] = set()
    components: list[dict[str, Any]] = []
    for key, label, accounts in INCOME_LINES:
        amount = sum(_float(income_statement.get(a, 0.0)) for a in accounts)
        used.update(accounts)
        components.append(_component(key, label, "income", amount, avg_nav))

    fx_amount = _float(income_statement.get(FX_GAIN_ACCOUNT, 0.0)) - _float(
        income_statement.get(FX_LOSS_ACCOUNT, 0.0)
    )
    used.update((FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT))
    components.append(
        _component("fx_pnl", "FX translation & conversion P&L", "income", fx_amount, avg_nav)
    )

    for key, label, accounts in EXPENSE_LINES:
        expense = sum(_float(income_statement.get(a, 0.0)) for a in accounts)
        used.update(accounts)
        components.append(_component(key, label, "expense", -expense, avg_nav))

    # Capture any other ledger income/expense accounts (e.g. expense:other) so the component
    # sum still reconciles exactly to ledger retained earnings.
    for account in sorted(income_statement):
        if account in used:
            continue
        value = _float(income_statement.get(account, 0.0))
        if abs(value) < 1e-9:
            used.add(account)
            continue
        try:
            typ = account_type(account)
        except ValueError:
            continue
        if typ == "income":
            components.append(
                _component(account, f"Other income ({account.split(':', 1)[1]})", "income", value, avg_nav)
            )
        elif typ == "expense":
            components.append(
                _component(account, f"Other expense ({account.split(':', 1)[1]})", "expense", -value, avg_nav)
            )
        used.add(account)
    return components


def _classify_asset_account(account: str) -> str:
    if account == "asset:cash":
        return "cash_operating"
    if account == "asset:parked_cash":
        return "cash_parked"
    if account == "asset:short_collateral" or account.startswith("asset:short_collateral:") or account == "asset:short_collateral_valuation":
        return "restricted_collateral"
    if account == "asset:securities" or account.startswith("asset:securities:"):
        return "securities_long"
    if (
        account == "asset:futures_margin"
        or account.startswith("asset:futures_margin:")
        or account in {"asset:futures_margin_valuation", "asset:margin_deposit", "asset:margin_deposit_valuation"}
    ):
        return "futures_margin"
    return "other_assets"


def _assets_from_balances(
    balances: Mapping[str, float],
) -> tuple[list[dict[str, Any]], float]:
    """Return period-end asset lines (debit-positive ledger balances) from signed balances."""
    grouped: dict[str, float] = {key: 0.0 for key, _label in _ASSET_LINES}
    other = 0.0
    for account, raw in balances.items():
        try:
            typ = account_type(account)
        except ValueError:
            continue
        if typ != "asset":
            continue
        key = _classify_asset_account(account)
        if key == "other_assets":
            other += _float(raw)
        else:
            grouped[key] += _float(raw)

    lines = [
        {"key": key, "label": label, "amount": float(grouped[key])}
        for key, label in _ASSET_LINES
    ]
    if abs(other) > 1e-9:
        lines.append({"key": "other_assets", "label": "FX valuation & other assets", "amount": float(other)})
    total = float(sum(item["amount"] for item in lines))
    return lines, total


def _assets_from_exposure(
    latest_exposure: Mapping[str, Any] | None,
) -> tuple[list[dict[str, Any]], float]:
    exposure = latest_exposure or {}
    grouped = {
        "cash_operating": _float(exposure.get("operating_cash")),
        "cash_parked": _float(exposure.get("parked_cash")),
        "restricted_collateral": _float(exposure.get("restricted_cash")),
        "securities_long": _float(exposure.get("securities")),
        "futures_margin": _float(exposure.get("futures_margin_deposit")),
    }
    lines = [
        {"key": key, "label": label, "amount": float(grouped.get(key, 0.0))}
        for key, label in _ASSET_LINES
    ]
    total = float(sum(item["amount"] for item in lines))
    return lines, total


def _liabilities_from_balances(
    balances: Mapping[str, float],
) -> tuple[list[dict[str, Any]], float]:
    """Return period-end liability lines (positive payable magnitudes) from signed balances.

    Ledger balances are debit-positive, so credit liability balances are negative; magnitude
    is `-balance`.  Unknown liability accounts are grouped into an "Other liabilities" line.
    """
    grouped: dict[str, float] = {key: 0.0 for key, _label, _prefixes in _LIABILITY_LINES}
    other = 0.0
    for account, raw in balances.items():
        try:
            typ = account_type(account)
        except ValueError:
            continue
        if typ != "liability":
            continue
        magnitude = -_float(raw)
        matched = False
        for key, _label, prefixes in _LIABILITY_LINES:
            if any(account == p or account.startswith(p + ":") for p in prefixes):
                grouped[key] += magnitude
                matched = True
                break
        if not matched:
            other += magnitude

    lines = [
        {"key": key, "label": label, "amount": float(grouped[key])}
        for key, label, _prefixes in _LIABILITY_LINES
    ]
    if abs(other) > 1e-9:
        lines.append({"key": "other_liabilities", "label": "Other liabilities", "amount": float(other)})
    total = float(sum(item["amount"] for item in lines))
    return lines, total


def _trial_balance_balances(
    trial_rows: list[Mapping[str, Any]] | None,
) -> dict[str, float]:
    balances: dict[str, float] = {}
    for row in trial_rows or []:
        account = str(row.get("account") or "")
        if not account:
            continue
        debit = _float(row.get("debit"))
        credit = _float(row.get("credit"))
        balances[account] = balances.get(account, 0.0) + (debit - credit)
    return balances


def _trial_has_assets(trial_rows: list[Mapping[str, Any]] | None) -> bool:
    for row in trial_rows or []:
        account = str(row.get("account") or "")
        if not account:
            continue
        try:
            if account_type(account) == "asset":
                return True
        except ValueError:
            continue
    return False


def _liabilities_from_trial_balance(
    trial_rows: list[Mapping[str, Any]] | None,
    latest_exposure: Mapping[str, Any] | None,
) -> tuple[list[dict[str, Any]], float]:
    balances = _trial_balance_balances(trial_rows)
    lines, total = _liabilities_from_balances(balances)
    # Older/partial payloads may omit liability trial-balance rows; fall back to exposure.
    if total == 0.0 and latest_exposure:
        fallback = {
            "liability:margin_loan": -abs(_float(latest_exposure.get("margin_loan"))),
            "liability:short_borrow_payable": -abs(_float(latest_exposure.get("short_borrow_payable"))),
            "liability:short_security": -abs(_float(latest_exposure.get("short_securities"))),
        }
        lines, total = _liabilities_from_balances(fallback)
    return lines, total


def _assemble(
    *,
    base_currency: str,
    income_statement: Mapping[str, float],
    assets: list[dict[str, Any]],
    total_assets: float,
    liabilities: list[dict[str, Any]],
    total_liabilities: float,
    avg_nav: float | None,
    opening_capital: float,
    ending_nav: float,
    retained_earnings: float,
    ledger_identity_error: float,
) -> dict[str, Any]:
    components = _build_components(income_statement, avg_nav)
    income_subtotal = sum(c["amount"] for c in components if c["kind"] == "income")
    expenses_subtotal = sum(c["amount"] for c in components if c["kind"] == "expense")
    net_pnl = income_subtotal + expenses_subtotal
    difference = opening_capital + net_pnl - ending_nav
    net_assets = total_assets - total_liabilities
    total_equity = opening_capital + retained_earnings
    balance_sheet_check = total_assets - total_liabilities - total_equity
    return {
        "base_currency": (base_currency or "").upper(),
        "components": components,
        "income_subtotal": float(income_subtotal),
        "expenses_subtotal": float(expenses_subtotal),
        "net_pnl": float(net_pnl),
        "retained_earnings": float(retained_earnings),
        "reconciliation": {
            "opening_capital": float(opening_capital),
            "net_pnl": float(net_pnl),
            "ending_nav": float(ending_nav),
            "difference": float(difference),
            "ledger_identity_error": float(ledger_identity_error),
        },
        "assets": assets,
        "total_assets": float(total_assets),
        "liabilities": liabilities,
        "total_liabilities": float(total_liabilities),
        "net_assets": float(net_assets),
        "equity": {
            "contributed_capital": float(opening_capital),
            "retained_earnings": float(retained_earnings),
            "total_equity": float(total_equity),
        },
        "balance_sheet_check": float(balance_sheet_check),
        "avg_nav": avg_nav,
    }


def build_pnl_attribution_from_ledger(
    ledger,
    *,
    avg_nav: float | None = None,
    base_currency: str | None = None,
) -> dict[str, Any]:
    """Build the P&L attribution + balance-sheet reconciliation from a live `Ledger`."""
    income_statement = {k: float(v) for k, v in ledger.income_statement().items()}
    base_balances = {k: float(v) for k, v in ledger.base_balances().items()}
    assets, total_assets = _assets_from_balances(base_balances)
    liabilities, total_liabilities = _liabilities_from_balances(base_balances)
    eq = ledger.equity_and_earnings()
    return _assemble(
        base_currency=base_currency or getattr(ledger, "base_currency", "") or "",
        income_statement=income_statement,
        assets=assets,
        total_assets=total_assets,
        liabilities=liabilities,
        total_liabilities=total_liabilities,
        avg_nav=avg_nav,
        opening_capital=_float(eq.get("contributed_capital")),
        ending_nav=_float(eq.get("net_assets")),
        retained_earnings=_float(eq.get("retained_earnings")),
        ledger_identity_error=_float(eq.get("accounting_identity_error")),
    )


def build_pnl_attribution_from_serialized(
    result: Mapping[str, Any],
    *,
    avg_nav: float | None = None,
    summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Rebuild the mini-report from a stored API result (used for older saved runs)."""
    trial = result.get("trial_balance") or {}
    trial_rows = trial.get("rows") if isinstance(trial, Mapping) else None
    income_statement: dict[str, float] = {}
    balances = _trial_balance_balances(trial_rows)
    for account, signed in balances.items():
        try:
            typ = account_type(account)
        except ValueError:
            continue
        if typ == "income":
            income_statement[account] = income_statement.get(account, 0.0) - signed
        elif typ == "expense":
            income_statement[account] = income_statement.get(account, 0.0) + signed

    # Fallback for payloads without trial-balance rows: derive from cost_totals.
    if not income_statement:
        costs = result.get("cost_totals") or {}
        if isinstance(costs, Mapping):
            for key, value in costs.items():
                v = _float(value)
                if key == "fx_pnl":
                    income_statement[FX_GAIN_ACCOUNT] = v
                elif key in {
                    "dividends", "interest_income", "realized_gain", "unrealized_gain", "futures_mtm"
                }:
                    income_statement[f"income:{key}"] = v
                elif key in {"commissions", "mer", "short_borrow_expense", "dividend_expense"}:
                    expense_key = {
                        "commissions": "commission", "mer": "mer",
                        "short_borrow_expense": "short_borrow", "dividend_expense": "dividend",
                    }[key]
                    income_statement[f"expense:{expense_key}"] = v
                elif key == "interest_expense":
                    income_statement["expense:interest"] = v

    exposure = result.get("exposure") or []
    latest_exposure = exposure[-1] if exposure and isinstance(exposure[-1], Mapping) else None
    if _trial_has_assets(trial_rows):
        assets, total_assets = _assets_from_balances(balances)
    else:
        assets, total_assets = _assets_from_exposure(latest_exposure)
    liabilities, total_liabilities = _liabilities_from_trial_balance(trial_rows, latest_exposure)

    identity = result.get("accounting_identity") or {}
    if not isinstance(identity, Mapping):
        identity = {}
    summary = summary or {}
    opening = _float(identity.get("contributed_capital"))
    ending = _float(identity.get("net_assets"))
    if not identity:
        opening = _float(summary.get("initial_capital"))
        ending = _float(summary.get("final_nav"))
    retained = _float(identity.get("retained_earnings"), ending - opening)
    identity_error = _float(identity.get("accounting_identity_error"))
    return _assemble(
        base_currency=str(result.get("base_currency") or trial.get("base_currency") or ""),
        income_statement=income_statement,
        assets=assets,
        total_assets=total_assets,
        liabilities=liabilities,
        total_liabilities=total_liabilities,
        avg_nav=avg_nav,
        opening_capital=opening,
        ending_nav=ending,
        retained_earnings=retained,
        ledger_identity_error=identity_error,
    )
