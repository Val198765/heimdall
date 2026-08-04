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
- Wash-sale disallowance prorates the disallowed loss to the *extent* of replacement shares
  acquired within the 61-day window (26 U.S.C. §1091), but does **not** carry the disallowed
  amount forward onto the replacement lot's cost basis (the real IRS mechanic defers the loss
  rather than erasing it) -- treated here as a permanently lost deduction, which is the
  conservative direction of error for an estimate.
- Short positions ARE lot-tracked on the short side (a short's "basis" is the sale proceeds,
  realized on cover; all short-sale gains are short-term by law). Wash-sale detection applies
  to short losses against same-symbol short re-opens within the window, same rule as longs.
- The "still held" half of the wash-sale rule (a pre-sale repurchase only disallows to the
  extent those shares are still held at the loss date) is approximated away: any repurchase
  within the window counts as replacement shares. Conservative in the direction of *more*
  disallowance for the pre-sale case; the audit-flagged all-or-nothing over-disallowance is
  fixed by quantity proration.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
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
    # The id of the purchase (see `TaxLotTracker._purchases`) that opened this lot -- lets the
    # wash-sale rule exclude *exactly* that purchase as "not a replacement" instead of excluding
    # every purchase sharing its date (which matters when two sleeves buy the same symbol on the
    # same day and wash detection is re-run at the fund level).
    purchase_id: int | None = None


@dataclass
class ShortLot:
    """A short position's "lot": the sale that opened it, at the sale price that becomes its
    cost basis. Realized on cover: `gain = qty * (sale_price - cover_price)`, always
    short-term. Mirrors `TaxLot` so the cover side can FIFO-consume oldest-short-first."""

    symbol: str
    open_date: pd.Timestamp
    quantity: float  # positive share count
    sale_price_per_share: float
    opening_short_id: int | None = None


@dataclass
class RealizedGain:
    symbol: str
    open_date: pd.Timestamp
    close_date: pd.Timestamp
    quantity: float
    proceeds: float
    cost_basis: float
    gain: float
    term: str  # "short" | "long" -- holding-period classification
    position_side: str = "long"  # "long" | "short" -- which side of the book the gain came from
    wash_sale_disallowed: bool = False
    disallowed_amount: float = 0.0
    # The id of the trade that opened the lot being closed -- the wash-sale rule skips exactly
    # this acquisition when counting replacement shares (see `TaxLot.purchase_id`).
    opening_trade_id: int | None = None
    # The quantity of that opening trade -- the (day, quantity) pair is the fund-level identity
    # for the same exclusion when ids collide across sleeves (each sleeve's tracker restarts
    # ids at 0, so a merged fund-level stream can't rely on id alone).
    opening_quantity: float | None = None


@dataclass
class TaxLotTracker:
    """FIFO per-symbol lot tracking (long and short) + realized-gain log. Call `.trade(...)`
    once per touched symbol per rebalance (same call site `run_share_based` already loops
    over), then `.apply_wash_sale_rule()` once after the full walk completes."""

    lots: dict[str, list[TaxLot]] = field(default_factory=dict)
    short_lots: dict[str, list[ShortLot]] = field(default_factory=dict)
    realized: list[RealizedGain] = field(default_factory=list)
    # Running total of dividend cash received over the run -- accumulated by the caller
    # (`run_share_based`'s dividend step) rather than derived here, since this tracker only
    # observes trades, not the daily dividend accrual loop.
    dividend_income: float = 0.0
    # Every long-side purchase ever recorded `(symbol, day, quantity, id)`, for the wash-sale
    # repurchase-window check. The id is the purchase's index in this list -- stable identity
    # for the "not a replacement" exclusion, see `TaxLot.purchase_id`.
    _purchases: list[tuple[str, pd.Timestamp, float, int]] = field(default_factory=list)
    # Every short-side open `(symbol, day, quantity, id)` -- the short-side analogue of
    # `_purchases`, used the same way for short losses.
    _short_opens: list[tuple[str, pd.Timestamp, float, int]] = field(default_factory=list)
    # Real net position per symbol (long AND short), the source of truth for "is this trade
    # opening/adding, or reducing/crossing through zero" -- deliberately NOT derived from
    # `sum(lot.quantity for lot in open_lots)`, since that sum is always >= 0 (short positions
    # hold no long lots), which would make a short position indistinguishable from flat and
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
        short_list = self.short_lots.setdefault(symbol, [])
        prior_net = self._net_qty.get(symbol, 0.0)
        self._net_qty[symbol] = prior_net + delta_qty

        if prior_net >= 0 and delta_qty > 0:
            # Opening or adding to a long position -- push a new lot, no realization.
            purchase_id = len(self._purchases)
            self._purchases.append((symbol, day, delta_qty, purchase_id))
            open_lots.append(TaxLot(symbol, day, delta_qty, price, purchase_id))
            return

        if prior_net <= 0 and delta_qty < 0:
            # Opening or adding to a short position -- record the short "lot" (sale price is its
            # basis); nothing realized until cover.
            short_qty = -delta_qty
            short_id = len(self._short_opens)
            self._short_opens.append((symbol, day, short_qty, short_id))
            short_list.append(ShortLot(symbol, day, short_qty, price, short_id))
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
                        position_side="long",
                        opening_trade_id=lot.purchase_id,
                        opening_quantity=(
                            self._purchases[lot.purchase_id][2] if lot.purchase_id is not None else None
                        ),
                    )
                )
                lot.quantity -= consumed
                remaining -= consumed
                if lot.quantity <= 1e-9:
                    open_lots.pop(0)
            # Any leftover beyond prior_net opens a new short -- now lot-tracked on the short
            # side too (see `ShortLot`).
            leftover = -delta_qty - prior_net
            if leftover > 1e-9:
                short_id = len(self._short_opens)
                self._short_opens.append((symbol, day, leftover, short_id))
                short_list.append(ShortLot(symbol, day, leftover, price, short_id))
            return

        # prior_net < 0 and delta_qty > 0: covering a short (possibly flipping to long if
        # delta_qty exceeds the short size). FIFO-consume short lots oldest-first; the gain is
        # (sale proceeds at open - repurchase cost at cover), always short-term.
        remaining = min(delta_qty, -prior_net)
        while remaining > 1e-9 and short_list:
            lot = short_list[0]
            consumed = min(lot.quantity, remaining)
            proceeds = consumed * lot.sale_price_per_share
            cost_basis = consumed * price
            gain = proceeds - cost_basis
            self.realized.append(
                RealizedGain(
                    symbol=symbol,
                    open_date=lot.open_date,
                    close_date=day,
                    quantity=consumed,
                    proceeds=proceeds,
                    cost_basis=cost_basis,
                    gain=gain,
                    term="short",  # all short-sale gains are short-term by law
                    position_side="short",
                    opening_trade_id=lot.opening_short_id,
                    opening_quantity=(
                        self._short_opens[lot.opening_short_id][2] if lot.opening_short_id is not None else None
                    ),
                )
            )
            lot.quantity -= consumed
            remaining -= consumed
            if lot.quantity <= 1e-9:
                short_list.pop(0)
        # Any excess beyond flat opens a new long lot.
        excess = delta_qty + prior_net  # prior_net is negative, so this is delta_qty - |prior_net|
        if excess > 1e-9:
            purchase_id = len(self._purchases)
            self._purchases.append((symbol, day, excess, purchase_id))
            open_lots.append(TaxLot(symbol, day, excess, price, purchase_id))

    def apply_wash_sale_rule(self) -> None:
        """Flags a realized loss as wash-sale disallowed to the extent of replacement shares
        acquired within WASH_SALE_WINDOW_DAYS calendar days before or after the loss -- the
        same symbol, by a *different* trade than the one that opened the lot being sold
        (otherwise every short-term loss would trivially flag itself, since a lot's own opening
        purchase always falls "before" its closing sale). Long losses are matched against
        repurchases; short losses against same-symbol short re-opens. See the module docstring
        for the (documented) simplifications.

        Purchases are sorted once per symbol and probed with `bisect` instead of a linear scan
        per realized loss -- O((purchases + losses) log purchases) instead of
        O(losses x purchases), which matters on a long daily-rebalance backtest where a single
        symbol can accumulate thousands of purchases and hundreds of realized losses."""
        purchases_by_symbol = _group_by_symbol(self._purchases)
        short_opens_by_symbol = _group_by_symbol(self._short_opens)
        _flag_wash_sales(self.realized, purchases_by_symbol, short_opens_by_symbol)


def _group_by_symbol(
    entries: list[tuple[str, pd.Timestamp, float, int]]
) -> dict[str, list[tuple[pd.Timestamp, float, int]]]:
    """Splits `(symbol, day, quantity, id)` entries into per-symbol sorted `(day, qty, id)` lists."""
    by_symbol: dict[str, list[tuple[pd.Timestamp, float, int]]] = {}
    for symbol, day, qty, entry_id in entries:
        by_symbol.setdefault(symbol, []).append((day, float(qty), int(entry_id)))
    for days in by_symbol.values():
        days.sort()
    return by_symbol


def _flag_wash_sales(
    realized: list[RealizedGain],
    purchases_by_symbol: dict[str, list[tuple[pd.Timestamp, float, int]]],
    short_opens_by_symbol: dict[str, list[tuple[pd.Timestamp, float, int]]],
    exclude_self: Callable[[pd.Timestamp, float, int], bool] | None = None,
) -> None:
    """The shared wash-sale pass over already-grouped purchase/short-open streams. Exposed as a
    module function (not just a tracker method) so a multi-sleeve caller can re-run it over the
    *fund-level* combined stream -- wash-sale rules are taxpayer-level, and a loss realized in
    one sleeve with a same-symbol repurchase in another sleeve within 30 days is a wash too
    (`api/portfolio.py`/`api/risk.py`'s `apply_fund_level_wash_sales`)."""
    window = timedelta(days=WASH_SALE_WINDOW_DAYS)
    for rg in realized:
        if rg.gain >= 0:
            continue
        candidates = (
            short_opens_by_symbol.get(rg.symbol, []) if rg.position_side == "short"
            else purchases_by_symbol.get(rg.symbol, [])
        )
        if not candidates:
            continue
        close_day = rg.close_date if isinstance(rg.close_date, pd.Timestamp) else pd.Timestamp(rg.close_date)
        open_day = rg.open_date if isinstance(rg.open_date, pd.Timestamp) else (
            pd.Timestamp(rg.open_date) if rg.open_date is not None else None
        )
        window_start = close_day - window
        window_end = close_day + window
        lo = bisect_left(candidates, (window_start, -1.0, -1))
        hi = bisect_right(candidates, (window_end, float("inf"), 1 << 62))
        replacement_qty = 0.0
        for day, qty, entry_id in candidates[lo:hi]:
            # The lot's own opening trade is not a "replacement" -- skip exactly that acquisition
            # by id when it's known (falls back to date identity for id-less records, e.g. tests).
            # NOTE: `position_side` (not `term`) picks the candidate stream above -- a long
            # position sold within a year has term="short" but its wash replacement is a
            # repurchase, not a short re-open.
            if exclude_self is not None:
                if exclude_self(day, qty, entry_id):
                    continue
            elif rg.opening_trade_id is not None and entry_id == rg.opening_trade_id:
                continue
            elif rg.opening_trade_id is None and open_day is not None and day == open_day:
                continue
            replacement_qty += qty
        if replacement_qty > 0:
            rg.wash_sale_disallowed = True
            # §1091 disallows the loss only *to the extent* of replacement shares -- a 10-share
            # repurchase against a 100-share loss disallows 10% of it, not the whole loss.
            rg.disallowed_amount = -rg.gain * min(1.0, replacement_qty / max(rg.quantity, 1e-9))


def apply_fund_level_wash_sales(
    realized_gains: list[RealizedGain],
    purchases: list[dict],
) -> None:
    """Re-runs wash-sale detection over a *combined* taxpayer-level stream (a multi-sleeve
    blend): resets every per-sleeve flag, then applies the same rule across all sleeves'
    purchase/short-open streams. `purchases` entries are the dicts `BacktestResult.tax_purchases`
    carries (`symbol`, `date` ISO, `quantity`, `id`, `side` "long"/"short"); `realized_gains`
    entries must be `RealizedGain`-shaped (the api layer rebuilds them from the concatenated
    per-sleeve dicts, e.g. `SimpleNamespace(**rg)`)."""
    long_stream: list[tuple[str, pd.Timestamp, float, int]] = []
    short_stream: list[tuple[str, pd.Timestamp, float, int]] = []
    for p in purchases:
        entry = (p["symbol"], pd.Timestamp(p["date"]), float(p["quantity"]), int(p["id"]))
        if p.get("side") == "short":
            short_stream.append(entry)
        else:
            long_stream.append(entry)
    purchases_by_symbol = _group_by_symbol(long_stream)
    short_opens_by_symbol = _group_by_symbol(short_stream)
    for rg in realized_gains:
        rg.wash_sale_disallowed = False
        rg.disallowed_amount = 0.0
        rg_open = (
            rg.open_date if isinstance(rg.open_date, pd.Timestamp)
            else (pd.Timestamp(rg.open_date) if rg.open_date is not None else None)
        )
        opening_qty = getattr(rg, "opening_quantity", None)
        if rg_open is not None and opening_qty is not None:
            # Fund-level identity: each sleeve's tracker restarts purchase ids at 0, so a merged
            # stream can't exclude "the lot's own opening purchase" by id -- use the (day,
            # quantity) pair instead, which uniquely identifies a purchase within a sleeve.
            def _exclude(day, qty, entry_id, _open=rg_open, _qty=opening_qty):
                return day == _open and abs(qty - _qty) < 1e-9
        else:
            def _exclude(day, qty, entry_id, _rg=rg):
                return day == _rg.open_date and abs(qty - _rg.quantity) < 1e-9
        _flag_wash_sales([rg], purchases_by_symbol, short_opens_by_symbol, exclude_self=_exclude)
