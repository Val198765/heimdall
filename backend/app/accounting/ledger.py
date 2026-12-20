"""Multi-currency double-entry general ledger.

Sign convention: debit-positive.  Every posting carries both a local-currency amount
(`amount`, `currency`) and its translated value in the book's base currency
(`base_amount`, `fx_rate`).  A journal entry must balance in base currency:
`sum(base_amount) == 0`.  Local-currency sums only balance per currency for same-currency
transactions -- an FX conversion deliberately debits one currency and credits another, with
the difference landing in `income:fx_gain`.

Account names are namespaced `<type>:<name>` where type is one of asset/liability/equity/
income/expense.  Running balances are cached in memory for O(1) reads; the full entry list
is the immutable audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable

_D = Decimal("0")
_TOL = Decimal("0.000001")
_QUANT = Decimal("0.00000001")
_ACCOUNT_TYPES = ("asset", "liability", "equity", "income", "expense")

# Canonical chart of accounts ---------------------------------------------------------------
CASH = "asset:cash"
PARKED_CASH = "asset:parked_cash"
SECURITIES = "asset:securities"
SHORT_SECURITY = "liability:short_security"
# Per-position / per-contract cash subaccounts (ledger-posted, not shadow memo balances).
SHORT_COLLATERAL = "asset:short_collateral"
SHORT_COLLATERAL_VALUATION = "asset:short_collateral_valuation"
FUTURES_MARGIN = "asset:futures_margin"
FUTURES_MARGIN_VALUATION = "asset:futures_margin_valuation"
# Legacy aggregate accounts retained as constants for compatibility; the accounting engine now
# posts per-contract futures margin into FUTURES_MARGIN:<SYMBOL>.
MARGIN_DEPOSIT = "asset:margin_deposit"
FX_VALUATION = "asset:fx_valuation"
MARGIN_DEPOSIT_VALUATION = "asset:margin_deposit_valuation"
MARGIN_LOAN = "liability:margin_loan"
CAPITAL = "equity:capital"
DIVIDEND_INCOME = "income:dividend"
INTEREST_INCOME = "income:interest"
INTEREST_EXPENSE = "expense:interest"
COMMISSION_EXPENSE = "expense:commission"
DIVIDEND_EXPENSE = "expense:dividend"
SHORT_BORROW_EXPENSE = "expense:short_borrow"
SHORT_BORROW_PAYABLE = "liability:short_borrow_payable"
REALIZED_GAIN = "income:realized_gain"
UNREALIZED_GAIN = "income:unrealized_gain"
FX_GAIN = "income:fx_gain"
FUTURES_MTM = "income:futures_mtm"
MER_EXPENSE = "expense:mer"
FX_LOSS = "expense:fx_loss"
OTHER_EXPENSE = "expense:other"


def d(value: Any) -> Decimal:
    """Coerce ints/floats/strings/Decimal to Decimal without float binary surprises."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:  # pragma: no cover - defensive
        raise ValueError(f"cannot convert {value!r} to Decimal") from exc


def _q(value: Any) -> Decimal:
    return d(value).quantize(_QUANT, rounding=ROUND_HALF_UP)


def account_type(account: str) -> str:
    prefix = account.split(":", 1)[0]
    if prefix not in _ACCOUNT_TYPES or ":" not in account:
        raise ValueError(f"account must be '<type>:<name>' with type in {_ACCOUNT_TYPES}: {account!r}")
    return prefix


@dataclass(slots=True)
class Posting:
    account: str
    amount: Decimal
    currency: str
    base_amount: Decimal
    fx_rate: Decimal = Decimal("1")

    def __post_init__(self) -> None:
        account_type(self.account)
        self.amount = _q(self.amount)
        self.base_amount = _q(self.base_amount)
        self.fx_rate = d(self.fx_rate)
        self.currency = self.currency.strip().upper()
        if not self.currency or len(self.currency) != 3:
            raise ValueError(f"currency must be a 3-letter code: {self.currency!r}")
        if self.fx_rate <= 0:
            raise ValueError(f"fx_rate must be positive: {self.fx_rate}")
        if self.amount != 0:
            expected = self.amount * self.fx_rate
            if abs(expected - self.base_amount) > _TOL:
                raise ValueError(
                    f"base_amount {self.base_amount} != amount*{self.fx_rate} on {self.account}"
                )

    @classmethod
    def local(
        cls,
        account: str,
        amount: Any,
        currency: str,
        fx_rate: Any = Decimal("1"),
        base_currency: str | None = None,
    ) -> Posting:
        """Build a posting in `currency`, translating at `fx_rate` (base units per unit local)."""
        amt = d(amount)
        rate = d(fx_rate)
        base = amt * rate
        return cls(account, amt, currency, base, rate)

    @classmethod
    def base(cls, account: str, amount: Any, base_currency: str) -> Posting:
        """Build a posting already denominated in the book's base currency."""
        amt = d(amount)
        return cls(account, amt, base_currency, amt, Decimal("1"))


@dataclass
class JournalEntry:
    date: date
    description: str
    postings: list[Posting]
    reference: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    id: int | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.date, datetime):
            self.date = self.date.date()
        if not self.postings:
            raise ValueError("journal entry needs at least two postings")
        total = sum((p.base_amount for p in self.postings), _D)
        if abs(total) > _TOL:
            raise ValueError(f"journal entry does not balance in base currency: {total}")
        for p in self.postings:
            if not isinstance(p, Posting):
                raise TypeError("postings must be Posting instances")


@dataclass
class TrialBalanceRow:
    account: str
    account_type: str
    debit: Decimal
    credit: Decimal


class Ledger:
    """In-memory double-entry journal with fast running balances."""

    def __init__(self, base_currency: str = "USD", entries: Iterable[JournalEntry] | None = None):
        self.base_currency = base_currency.strip().upper()
        if len(self.base_currency) != 3:
            raise ValueError("base_currency must be a 3-letter code")
        self.entries: list[JournalEntry] = []
        self._local: dict[tuple[str, str], Decimal] = {}
        self._local_by_account: dict[str, dict[str, Decimal]] = {}
        self._base: dict[str, Decimal] = {}
        self._net_assets_cached: Decimal = _D
        self._next_id = 1
        for entry in entries or []:
            self._append(entry)

    # -- posting ---------------------------------------------------------------------------
    def post(
        self,
        day: date,
        description: str,
        postings: list[Posting],
        *,
        reference: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> JournalEntry:
        entry = JournalEntry(
            date=day,
            description=description,
            postings=list(postings),
            reference=reference,
            metadata=dict(metadata or {}),
        )
        self._append(entry)
        return entry

    def _append(self, entry: JournalEntry) -> None:
        if not isinstance(entry, JournalEntry):
            raise TypeError("expected JournalEntry")
        # Re-validate in case someone mutated a posting after construction.
        total = sum((p.base_amount for p in entry.postings), _D)
        if abs(total) > _TOL:
            raise ValueError(f"journal entry does not balance in base currency: {total}")
        if entry.id is None:
            entry.id = self._next_id
            self._next_id += 1
        elif entry.id >= self._next_id:
            self._next_id = entry.id + 1
        if entry.created_at is None:
            entry.created_at = datetime.now(timezone.utc)
        self.entries.append(entry)
        for p in entry.postings:
            key = (p.account, p.currency)
            self._local[key] = self._local.get(key, _D) + p.amount
            by_ccy = self._local_by_account.setdefault(p.account, {})
            by_ccy[p.currency] = by_ccy.get(p.currency, _D) + p.amount
            self._base[p.account] = self._base.get(p.account, _D) + p.base_amount
            if account_type(p.account) in ("asset", "liability"):
                self._net_assets_cached += p.base_amount

    # -- queries ---------------------------------------------------------------------------
    def _entries_until(self, as_of: date | None) -> Iterable[JournalEntry]:
        if as_of is None:
            return self.entries
        return (e for e in self.entries if e.date <= as_of)

    def local_balance(self, account: str, currency: str, as_of: date | None = None) -> Decimal:
        currency = currency.upper()
        if as_of is None:
            return self._local.get((account, currency), _D)
        return sum(
            (p.amount for e in self._entries_until(as_of) for p in e.postings
             if p.account == account and p.currency == currency),
            _D,
        )

    def base_balance(self, account: str, as_of: date | None = None) -> Decimal:
        if as_of is None:
            return self._base.get(account, _D)
        return sum(
            (p.base_amount for e in self._entries_until(as_of) for p in e.postings
             if p.account == account),
            _D,
        )

    def local_balances(self, as_of: date | None = None) -> dict[str, dict[str, Decimal]]:
        if as_of is None:
            out: dict[str, dict[str, Decimal]] = {}
            for (account, currency), bal in self._local.items():
                out.setdefault(account, {})[currency] = bal
            return out
        out = {}
        for e in self._entries_until(as_of):
            for p in e.postings:
                out.setdefault(p.account, {})
                out[p.account][p.currency] = out[p.account].get(p.currency, _D) + p.amount
        return out

    def account_local_balances(self, account: str) -> dict[str, Decimal]:
        """O(currencies-on-account) local balances for one account, from the running cache."""
        return dict(self._local_by_account.get(account, {}))

    def base_balances(self, as_of: date | None = None) -> dict[str, Decimal]:
        if as_of is None:
            return dict(self._base)
        out: dict[str, Decimal] = {}
        for e in self._entries_until(as_of):
            for p in e.postings:
                out[p.account] = out.get(p.account, _D) + p.base_amount
        return out

    def balances_by_type(self, as_of: date | None = None) -> dict[str, Decimal]:
        out = {t: _D for t in _ACCOUNT_TYPES}
        for account, bal in self.base_balances(as_of).items():
            out[account_type(account)] += bal
        return out

    def trial_balance(self, as_of: date | None = None) -> dict[str, Any]:
        rows: list[TrialBalanceRow] = []
        total_debit = _D
        total_credit = _D
        for account, bal in sorted(self.base_balances(as_of).items()):
            if bal == 0:
                continue
            if bal > 0:
                rows.append(TrialBalanceRow(account, account_type(account), bal, _D))
                total_debit += bal
            else:
                rows.append(TrialBalanceRow(account, account_type(account), _D, -bal))
                total_credit += -bal
        return {
            "base_currency": self.base_currency,
            "rows": rows,
            "total_debit": total_debit,
            "total_credit": total_credit,
            "balanced": abs(total_debit - total_credit) <= _TOL,
        }

    def net_assets(self, as_of: date | None = None) -> Decimal:
        """Assets minus liabilities in base currency.  Liabilities are credit balances (negative
        under debit-positive convention), so signed asset + signed liability balances already
        equal net assets. O(1) for the current (unfiltered) ledger state."""
        if as_of is None:
            return self._net_assets_cached
        balances = self.base_balances(as_of)
        return sum(
            (bal for acct, bal in balances.items() if account_type(acct) in ("asset", "liability")),
            _D,
        )

    def equity_and_earnings(self, as_of: date | None = None) -> dict[str, Decimal]:
        t = self.balances_by_type(as_of)
        contributed = -t["equity"]
        earnings = -(t["income"] + t["expense"])
        return {
            "contributed_capital": contributed,
            "retained_earnings": earnings,
            "net_assets": self.net_assets(as_of),
            "accounting_identity_error": self.net_assets(as_of) - (contributed + earnings),
        }

    def income_statement(self, as_of: date | None = None) -> dict[str, Decimal]:
        """Period-to-date income/expense by account, expressed as positive income / expense."""
        out: dict[str, Decimal] = {}
        for account, bal in sorted(self.base_balances(as_of).items()):
            typ = account_type(account)
            if typ == "income":
                out[account] = -bal
            elif typ == "expense":
                out[account] = bal
        return out

    def cumulative_pnl(self, as_of: date | None = None) -> Decimal:
        t = self.balances_by_type(as_of)
        return -(t["income"] + t["expense"])
