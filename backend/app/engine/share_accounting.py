"""Whole-share, dividend/split-aware NAV accounting -- an alternative to BacktestEngine's
default continuous-weight return multiplier.

The default engine treats a strategy's target weights as continuously divisible fractional
exposure and derives returns directly from price changes (see `engine/backtest.py`). That's a
fine, fast approximation for research, but it assumes infinitely divisible share counts, and it
has no cash account to model dividend timing against. This module instead walks the book share
by share:

- Positions are whole shares (rounded to the nearest integer at each rebalance; can be negative
  for a short, though whole-share short-selling mechanics -- borrow cost, locate risk -- are
  not modeled here, only the share-count/cash arithmetic).
- A cash dividend received on a held position is *not* redeployed the same day -- it's
  recognized in NAV immediately (it's real, owned cash) but accrues in `pending_cash` until the
  next rebalance (execute) date rather than being reinvested the moment it's paid.
- Splits need no explicit handling here: `close` is CAPITAL-adjusted (see
  `app/data/norgate_feed.py`), meaning it's already continuous/comparable across a split
  boundary by construction -- a share count valued against it doesn't need adjusting on a split
  date. (`split_ratio` is still computed and carried on the bars as a fact about the symbol, for
  reporting "a split happened here" -- just not applied to share counts in this NAV walk, since
  that would double-count the split against an already-adjusted price.)
- `min_cash_pct` reserves a floor fraction of NAV as uninvested cash; `max_gross_leverage` caps
  gross dollar exposure as a multiple of NAV (negative cash = margin borrowing funds the rest)
  -- whichever constraint is tighter binds, applied by uniformly scaling the strategy's target
  weights down (never up) to fit, via `engine/exposure.py::investable_fraction` (shared with
  `live/rebalance.py` so the two can't silently diverge again -- this module's own inline
  version of the formula previously had a real bug: `min(max_gross_leverage, max(0.0, 1.0 -
  min_cash_pct))` evaluates to `min(max_gross_leverage, 1.0)` whenever `min_cash_pct == 0` (the
  default), silently capping gross exposure at 1.0x even when a higher `max_gross_leverage` was
  explicitly configured -- fixed 2026-08-01, see docs/ENGINE_ISSUES.md).
- Idle or borrowed cash earns/costs nothing *inside* this walk -- financing interest on any
  leverage is charged afterward by the same `apply_cost_model` the default engine uses, fed by
  this module's `leverage` series. That keeps the gross-vs-cost separation identical to the
  rest of the engine: this module only ever produces a *gross* return series.

Returns `(gross_returns, turnover, leverage, long_exposure, short_exposure)` -- long/short are
split by the sign of each day's share count (a real, already-known fact; no new short-mechanics
modeling needed), same convention `BacktestEngine.run`'s continuous-weight path uses, so this is
a drop-in alternative feed into `apply_cost_model`/the Reg T margin ledger -- everything
downstream (cost/financing/MER, every ex-post metric, margin diagnostics) is unaffected by which
mode produced them. (Before 2026-08-03 this only returned the combined `leverage` figure, and
`engine/backtest.py` fed the whole thing in as `long_exposure` with `short_exposure` hardcoded to
0 -- silently misclassifying every short position as long for Reg T purposes. For a
market-neutral book that collapsed the ~25% free cash a real 50/50 long/short split generates
down to ~0%, so an ordinary 1-2% cash floor triggered a spurious maintenance breach on most
trading days. Confirmed and fixed the same day it was reported.)
"""

from __future__ import annotations

import pandas as pd

from app.engine.exposure import investable_fraction
from app.engine.tax_lots import TaxLotTracker


def _trade_reason(prior_qty: float, target_qty: float) -> str:
    """Classifies a share-count change by its position effect -- open/add/reduce/close on
    either side, or a flip straight through zero. This is what a real broker/PMS trade blotter
    means by "reason": what the trade *did* to the position, not the strategy's own alpha
    rationale for wanting it (`on_rebalance` is an opaque user function; the engine has no way
    to introspect *why* it chose a weight, only what changed as a result)."""
    if prior_qty == 0:
        return "Open Long" if target_qty > 0 else "Open Short"
    if prior_qty > 0:
        if target_qty <= 0:
            return "Flip Long to Short" if target_qty < 0 else "Close Long"
        return "Add to Long" if target_qty > prior_qty else "Reduce Long"
    # prior_qty < 0
    if target_qty >= 0:
        return "Flip Short to Long" if target_qty > 0 else "Close Short"
    return "Add to Short" if target_qty < prior_qty else "Reduce Short"


def run_share_based(
    weights_history: pd.DataFrame,
    bars_by_symbol: dict[str, pd.DataFrame],
    trading_days: list[pd.Timestamp],
    execute_day_of: dict[pd.Timestamp, pd.Timestamp],
    aum: float,
    min_cash_pct: float = 0.0,
    max_gross_leverage: float = 1.0,
    tax_tracker: TaxLotTracker | None = None,
    blotter: list[dict] | None = None,
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """Returns `(gross_returns, turnover, leverage, long_exposure, short_exposure)` -- the last
    two are fractions of NAV (not dollars), split by the sign of each day's share count, same
    convention `engine/backtest.py`'s continuous-weight path already uses.

    `execute_day_of` maps each signal day to its execute day (close of N+1, same timing
    model as `BacktestEngine.run`) -- a rebalance happens on `day` iff `day` is a value in
    `execute_day_of`. Every day in `trading_days` still accrues dividends/splits and gets a
    NAV mark, rebalance or not.

    `tax_tracker`, when supplied (see `engine/tax_lots.py`), is fed every touched symbol's
    share delta and trade price at each rebalance -- purely an observer of the trades this
    function already computes, no effect on the NAV walk itself.

    `blotter`, when supplied, is appended one dict per executed trade (`date`, `symbol`,
    `side`, `reason`, `quantity`, `price`, `trade_value`) -- the raw facts of what traded, at
    what price, for how much. Deliberately does not compute commission/slippage here: pricing a
    trade's cost is `analytics/costs.py`'s job (bps-of-turnover, priced portfolio-wide), and
    this module only ever produces gross facts -- see the module docstring. The caller
    (`engine/backtest.py`) attaches a per-trade cost estimate afterward, from the same bps rates
    applied to the portfolio total, so the blotter's total matches the reported cost totals."""

    # Pre-align both series onto the full `trading_days` axis as wide (day x symbol) matrices,
    # same trick as `BacktestEngine.run`'s `close_df` -- one bulk reindex/fillna up front instead
    # of a pandas Series `.get(day, 0.0)` label lookup per symbol per day. `fillna(0.0)`
    # reproduces `.get(day, 0.0)`'s exact default for a day outside a symbol's own listed range
    # (not-yet-listed / already-delisted), which the `price <= 0` check below already treats as
    # "no tradable price today".
    close_df = pd.DataFrame(
        {s: df["close"] for s, df in bars_by_symbol.items() if df is not None and not df.empty}
    ).reindex(trading_days).fillna(0.0)
    dividend_df = pd.DataFrame(
        {
            s: (df["dividend"] if "dividend" in df.columns else pd.Series(0.0, index=df.index))
            for s, df in bars_by_symbol.items()
            if df is not None and not df.empty
        }
    ).reindex(trading_days).fillna(0.0)

    col_index = {s: i for i, s in enumerate(close_df.columns)}
    close_np = close_df.to_numpy()
    dividend_np = dividend_df.to_numpy()

    # Signal day -> its target weights, re-keyed by the execute day they take effect on.
    rebalance_on: dict[pd.Timestamp, dict[str, float]] = {
        execute_day_of[signal_day]: row.dropna().to_dict()
        for signal_day, row in weights_history.iterrows()
        if signal_day in execute_day_of
    }

    investable = investable_fraction(min_cash_pct, max_gross_leverage)

    cash = aum
    pending_cash = 0.0
    shares: dict[str, float] = {}

    nav_by_day: dict[pd.Timestamp, float] = {}
    turnover_by_day: dict[pd.Timestamp, float] = {}
    leverage_by_day: dict[pd.Timestamp, float] = {}
    long_exposure_by_day: dict[pd.Timestamp, float] = {}
    short_exposure_by_day: dict[pd.Timestamp, float] = {}
    prev_nav = aum

    for day_idx, day in enumerate(trading_days):
        close_row = close_np[day_idx]
        div_row = dividend_np[day_idx]

        # 1. Dividends: owed today, but only deployed at the *next* rebalance below. (Splits
        # need no step here -- see the module docstring for why.)
        for s, qty in shares.items():
            ci = col_index.get(s)
            div = div_row[ci] if ci is not None else 0.0
            if div:
                pending_cash += qty * div
                if tax_tracker is not None:
                    # float(): `div` is a numpy scalar from the price-matrix row -- see
                    # tax_lots.py::trade's own normalization comment for why this matters for
                    # JSON serialization of the eventual tax summary.
                    tax_tracker.dividend_income += float(qty * div)

        turnover_dollars = 0.0

        # 2. Rebalance, if `day` is some earlier signal's execute day.
        if day in rebalance_on:
            cash += pending_cash
            pending_cash = 0.0

            position_value = sum(
                qty * close_row[col_index[s]] for s, qty in shares.items() if s in col_index
            )
            nav = cash + position_value

            target_weights = rebalance_on[day]
            gross_weight = sum(abs(w) for w in target_weights.values())
            scale = (
                1.0
                if gross_weight <= investable or gross_weight == 0
                else investable / gross_weight
            )

            new_shares: dict[str, float] = {}
            touched = set(target_weights) | set(shares)
            for s in touched:
                ci = col_index.get(s)
                # float(): `close_row[ci]` is a numpy scalar (float32) from the price-matrix
                # row -- see tax_lots.py::trade's own normalization comment. Left un-normalized,
                # `price`/`trade_value` below stay numpy-typed, which pydantic/FastAPI can't
                # JSON-serialize once they reach the blotter in the API response (confirmed via
                # a real "Unable to serialize unknown type: numpy.float32" 500).
                price = float(close_row[ci]) if ci is not None else None
                prior_qty = shares.get(s, 0.0)
                if price is None or price <= 0:
                    if prior_qty:
                        new_shares[s] = prior_qty  # can't trade without a price today, hold
                    continue
                target_dollars = target_weights.get(s, 0.0) * scale * nav
                target_qty = float(round(target_dollars / price))
                if target_qty != 0:
                    new_shares[s] = target_qty
                delta_qty = target_qty - prior_qty
                turnover_dollars += abs(delta_qty * price)
                if delta_qty != 0:
                    if tax_tracker is not None:
                        tax_tracker.trade(s, day, delta_qty, price)
                    if blotter is not None:
                        blotter.append({
                            "date": day,
                            "symbol": s,
                            "side": "Buy" if delta_qty > 0 else "Sell",
                            "reason": _trade_reason(prior_qty, target_qty),
                            "quantity": abs(delta_qty),
                            "price": price,
                            "trade_value": abs(delta_qty * price),
                        })

            traded_value = sum(
                (new_shares.get(s, 0.0) - shares.get(s, 0.0)) * close_row[col_index[s]]
                for s in touched
                if s in col_index
            )
            cash -= traded_value
            shares = new_shares

        # 3. Daily mark, rebalance or not. `pending_cash` is real, owned cash the moment a
        # dividend is paid -- it belongs in NAV immediately. What's delayed to the next
        # rebalance is only its *redeployment* into new positions, not its recognition.
        position_value = sum(
            qty * close_row[col_index[s]] for s, qty in shares.items() if s in col_index
        )
        nav = cash + pending_cash + position_value
        nav_by_day[day] = nav
        turnover_by_day[day] = turnover_dollars / prev_nav if prev_nav else 0.0
        # `shares` already carries signed quantities (negative = short), so long/short dollar
        # exposure is a straightforward split by sign -- no new short-mechanics modeling needed
        # (this module still doesn't model borrow cost/locate risk, see the module docstring),
        # just correctly labeling money that was already being tracked. Previously this only
        # returned the combined gross figure, which `engine/backtest.py` then fed into the Reg T
        # margin ledger as `long_exposure=<the whole book>, short_exposure=0` -- silently
        # misclassifying every short position as long. For a market-neutral L/S book that made
        # the ledger's `short_mv` column always read 0 and collapsed the natural ~25% Reg T free
        # cash a real 50/50 long/short split generates down to ~0%, so a routine 1-2% cash floor
        # (fine for the real math) triggered a spurious "maintenance breach" on most trading
        # days. Confirmed via a real run: 123 phantom forced-liquidation days on a strategy
        # that was never actually in violation.
        long_mv = sum(
            qty * close_row[col_index[s]] for s, qty in shares.items() if s in col_index and qty > 0
        )
        short_mv = sum(
            -qty * close_row[col_index[s]] for s, qty in shares.items() if s in col_index and qty < 0
        )
        long_exposure_by_day[day] = long_mv / nav if nav else 0.0
        short_exposure_by_day[day] = short_mv / nav if nav else 0.0
        leverage_by_day[day] = (long_mv + short_mv) / nav if nav else 0.0
        prev_nav = nav

    nav_series = pd.Series(nav_by_day).sort_index()
    gross_returns = nav_series.pct_change(fill_method=None).dropna()
    turnover_series = pd.Series(turnover_by_day).sort_index().reindex(gross_returns.index).fillna(0.0)
    leverage_series = pd.Series(leverage_by_day).sort_index().reindex(gross_returns.index).fillna(0.0)
    long_exposure_series = pd.Series(long_exposure_by_day).sort_index().reindex(gross_returns.index).fillna(0.0)
    short_exposure_series = pd.Series(short_exposure_by_day).sort_index().reindex(gross_returns.index).fillna(0.0)
    return gross_returns, turnover_series, leverage_series, long_exposure_series, short_exposure_series
