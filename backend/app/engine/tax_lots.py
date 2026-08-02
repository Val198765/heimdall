"""FIFO tax-lot cost-basis tracking -- realized gain/loss, short vs. long-term holding-period
classification, and US wash-sale disallowance, for `engine/share_accounting.py`'s whole-share
NAV walk.

Only meaningful in whole-share mode: the default continuous-weight engine (`engine/backtest.py`)
never materializes real share counts, so there is nothing to hold a cost basis against. This
module is a pure trade-ledger consumer -- it does not compute prices or quantities itself, only
consumes the `(symbol, day, delta_qty, price)` sequence `run_share_based` already produces at
each rebalance.

**Documented simplifications, not silent gaps** (same discipline `analytics/costs.py` uses for
its own flat-rate simplifications):
- FIFO lot consumption only -- no specific-lot identification (a real broker lets an investor
  choose which lot to sell; this always consumes the oldest open lot first).
- Wash-sale disallowance flags the loss and excludes it from `analytics/taxes.py`'s netting, but
  does **not** carry the disallowed amount forward onto the replacement lot's cost basis (the
  real IRS mechanic defers the loss rather than erasing it) -- treated here as a permanently lost
  deduction, which is the conservative direction of error for an estimate.
- Short positions are not given lot-based cost-basis treatment (a short's "basis" is the sale
  proceeds, realized on cover, not on open) -- `TaxLotTracker.trade` only tracks long-side lots;
  a negative running position for a symbol is left untracked for tax purposes. `run_share_based`
  does not model whole-share short mechanics either (see that module's own docstring), so this is
  not a new limitation introduced here.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import timedelta

import pandas as pd

WASH_SALE_WINDOW_DAYS = 30


@dataclass
class TaxLot:
    symbol: str
    open_date: pd.Timestamp
    quantity: float
    cost_basis_per_share: float


@dataclass
class RealizedGain:
    symbol: str
    open_date: pd.Timestamp
    close_date: pd.Timestamp
    quantity: float
    proceeds: float
    cost_basis: float
    gain: float
    term: str  # "short" | "long"
    wash_sale_disallowed: bool = False
    disallowed_amount: float = 0.0


@dataclass
class TaxLotTracker:
    """FIFO per-symbol lot tracking + realized-gain log. Call `.trade(...)` once per touched
    symbol per rebalance (same call site `run_share_based` already loops over), then
    `.apply_wash_sale_rule()` once after the full walk completes."""

    lots: dict[str, list[TaxLot]] = field(default_factory=dict)
    realized: list[RealizedGain] = field(default_factory=list)
    # Running total of dividend cash received over the run -- accumulated by the caller
    # (`run_share_based`'s dividend step) rather than derived here, since this tracker only
    # observes trades, not the daily dividend accrual loop.
    dividend_income: float = 0.0
    # Every long-side purchase ever recorded, for the wash-sale repurchase-window check.
    _purchases: list[tuple[str, pd.Timestamp]] = field(default_factory=list)
    # Real net position per symbol (long AND short), the source of truth for "is this trade
    # opening/adding, or reducing/crossing through zero" -- deliberately NOT derived from
    # `sum(lot.quantity for lot in open_lots)`, since that sum is always >= 0 (short positions
    # hold no lots), which would make a short position indistinguishable from flat and
    # misclassify a short-cover as a fresh long purchase.
    _net_qty: dict[str, float] = field(default_factory=dict)

    def trade(self, symbol: str, day: pd.Timestamp, delta_qty: float, price: float) -> None:
        if delta_qty == 0 or price is None or price <= 0:
            return
        # Normalize to native Python floats -- `price`/`delta_qty` arrive as numpy scalars
        # (numpy.float32 for the real Parquet-backed feed, whose cached prices are stored as
        # float32) from `share_accounting.py`'s numpy-array rebalance loop. Left un-normalized,
        # every derived field (lot cost basis, proceeds, gain) stays numpy-typed, which
        # `RealizedGain.__dict__` then carries straight into the API response -- FastAPI/pydantic
        # can't JSON-serialize numpy.float32, only plain Python floats.
        delta_qty = float(delta_qty)
        price = float(price)

        open_lots = self.lots.setdefault(symbol, [])
        prior_net = self._net_qty.get(symbol, 0.0)
        self._net_qty[symbol] = prior_net + delta_qty

        if prior_net >= 0 and delta_qty > 0:
            # Opening or adding to a long position -- push a new lot, no realization.
            open_lots.append(TaxLot(symbol, day, delta_qty, price))
            self._purchases.append((symbol, day))
            return

        if prior_net <= 0 and delta_qty < 0:
            # Opening or adding to a short position -- no lot-based cost basis tracked
            # (see module docstring). Nothing to realize.
            return

        if prior_net > 0:
            # Reducing/closing a long position (delta_qty < 0), FIFO -- possibly flipping to
            # short if |delta_qty| exceeds prior_net.
            remaining = min(-delta_qty, prior_net)
            while remaining > 1e-9 and open_lots:
                lot = open_lots[0]
                consumed = min(lot.quantity, remaining)
                proceeds = consumed * price
                cost_basis = consumed * lot.cost_basis_per_share
                gain = proceeds - cost_basis
                anniversary = lot.open_date + pd.DateOffset(years=1)
                term = "long" if day > anniversary else "short"
                self.realized.append(
                    RealizedGain(
                        symbol=symbol,
                        open_date=lot.open_date,
                        close_date=day,
                        quantity=consumed,
                        proceeds=proceeds,
                        cost_basis=cost_basis,
                        gain=gain,
                        term=term,
                    )
                )
                lot.quantity -= consumed
                remaining -= consumed
                if lot.quantity <= 1e-9:
                    open_lots.pop(0)
            # Any leftover beyond prior_net opens a new short -- not lot-tracked, per the
            # module docstring. Nothing further to do for it here.
            return

        # prior_net < 0 and delta_qty > 0: covering a short (possibly flipping to long if
        # delta_qty exceeds the short size). Covering the short itself is not lot-tracked (see
        # module docstring) -- only the excess beyond flat, if any, opens a new long lot.
        excess = delta_qty + prior_net  # prior_net is negative, so this is delta_qty - |prior_net|
        if excess > 1e-9:
            open_lots.append(TaxLot(symbol, day, excess, price))
            self._purchases.append((symbol, day))

    def apply_wash_sale_rule(self) -> None:
        """Flags a realized loss as wash-sale disallowed when the same symbol was repurchased
        (by a *different* purchase than the one that opened the lot being sold -- otherwise
        every short-term loss would trivially flag itself, since a lot's own opening purchase
        always falls "before" its closing sale) within WASH_SALE_WINDOW_DAYS calendar days
        before or after the loss-realizing trade.

        Purchases are sorted once per symbol and probed with `bisect` instead of a linear scan
        per realized loss -- O((purchases + losses) log purchases) instead of
        O(losses x purchases), which matters on a long daily-rebalance backtest where a single
        symbol can accumulate thousands of purchases and hundreds of realized losses."""
        purchases_by_symbol: dict[str, list[pd.Timestamp]] = {}
        for symbol, day in self._purchases:
            purchases_by_symbol.setdefault(symbol, []).append(day)
        for days in purchases_by_symbol.values():
            days.sort()

        window = timedelta(days=WASH_SALE_WINDOW_DAYS)
        for rg in self.realized:
            if rg.gain >= 0:
                continue
            candidates = purchases_by_symbol.get(rg.symbol, [])
            if not candidates:
                continue
            window_start = rg.close_date - window
            window_end = rg.close_date + window
            lo = bisect_left(candidates, window_start)
            hi = bisect_right(candidates, window_end)
            replacement_bought = any(p != rg.open_date for p in candidates[lo:hi])
            if replacement_bought:
                rg.wash_sale_disallowed = True
                rg.disallowed_amount = -rg.gain
