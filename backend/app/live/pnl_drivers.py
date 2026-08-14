"""What drove the live account's P&L today and yesterday, broken down by position.

Today's figures are IBKR's own real per-position daily P&L (`IBKRClient.get_position_daily_pnl`,
`reqPnLSingle`) -- live and exact, but (like the account-level `reqPnL`) a "since this morning"
figure with no history of its own; there is nothing to query for any earlier day.

Yesterday's figures are therefore a reconstruction, not a broker readout: today's position sizes
times the prior session's price move (`Norgate close[yesterday] - close[day before]`). That's a
real approximation -- correct only for positions whose size hasn't changed since the day before
yesterday. `positions_changed_since` flags which held symbols the blotter shows a submission for
in that window, so the UI can mark those figures unreliable instead of presenting them as exact.
"""

from __future__ import annotations

from datetime import date, timedelta

from pydantic import BaseModel

from app.core.blotter_store import BlotterEntry
from app.data.feed import DataFeed, get_eod_bars_bulk
from app.live.ibkr_client import PositionDetail


class PnlDriver(BaseModel):
    symbol: str
    pnl: float


class PnlDriversResult(BaseModel):
    ok: bool
    today: list[PnlDriver] = []
    yesterday: list[PnlDriver] = []
    yesterday_date: str | None = None
    day_before_date: str | None = None
    # Held symbols with a blotter submission on/after `day_before_date` -- their `yesterday`
    # figure assumes an unchanged position size across that window, so it's unreliable for these.
    positions_changed_since: list[str] = []
    error: str | None = None


def compute_yesterday_drivers(
    positions: list[PositionDetail],
    feed: DataFeed,
    blotter: list[BlotterEntry],
    today: date,
) -> PnlDriversResult:
    if not positions:
        return PnlDriversResult(ok=True)

    symbols = [p.symbol for p in positions]
    qty_by_symbol = {p.symbol: p.quantity for p in positions}

    # Generous padding for weekends/holidays -- we only ever use the last 2 rows returned.
    start = today - timedelta(days=14)
    bars_by_symbol = get_eod_bars_bulk(feed, symbols, start, today)

    yesterday_rows: list[PnlDriver] = []
    yesterday_date: str | None = None
    day_before_date: str | None = None
    for symbol in symbols:
        bars = bars_by_symbol.get(symbol)
        if bars is None or len(bars) < 2:
            continue
        last_two = bars.tail(2)
        d_before, d_yesterday = last_two.index[0], last_two.index[1]
        close_before, close_yesterday = last_two["close"].iloc[0], last_two["close"].iloc[1]
        yesterday_date = str(d_yesterday.date())
        day_before_date = str(d_before.date())
        pnl = qty_by_symbol[symbol] * (close_yesterday - close_before)
        yesterday_rows.append(PnlDriver(symbol=symbol, pnl=float(pnl)))

    positions_changed_since: list[str] = []
    if day_before_date is not None:
        window_start = date.fromisoformat(day_before_date)
        touched = {
            t.symbol
            for e in blotter
            if date.fromisoformat(e.timestamp[:10]) >= window_start
            for t in e.trades
        }
        positions_changed_since = sorted(touched & set(symbols))

    yesterday_rows.sort(key=lambda r: r.pnl, reverse=True)
    return PnlDriversResult(
        ok=True,
        yesterday=yesterday_rows,
        yesterday_date=yesterday_date,
        day_before_date=day_before_date,
        positions_changed_since=positions_changed_since,
    )
