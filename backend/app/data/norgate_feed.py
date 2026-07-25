"""Norgate Data adapter, implementing the DataFeed protocol.

Requires the Norgate Data Updater running locally and the `norgatedata` package.
This is the canonical EOD source: prices, index constituents, and corporate-action-adjusted
history all come from here.
"""

from __future__ import annotations

from datetime import date

import pandas as pd


class NorgateFeed:
    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        import norgatedata

        prices = norgatedata.price_timeseries(
            symbol,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            format="pandas-dataframe",
        )
        return prices.rename(
            columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"}
        )

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        import norgatedata

        return norgatedata.index_constituents(index_symbol, as_of.isoformat())
