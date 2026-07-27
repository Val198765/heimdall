"""Smoke test: pull real index membership data from Norgate.

Run with: .venv/Scripts/python scripts/test_norgate_constituents.py
"""

from __future__ import annotations

import norgatedata

WATCHLIST = "Dow Jones Industrial Average Current & Past"


def main() -> None:
    symbols = norgatedata.watchlist_symbols(WATCHLIST)
    print(f"{WATCHLIST}: {len(symbols)} symbols")
    print(symbols[:15])

    sample = symbols[0]
    print(f"\n{sample} index membership (tail):")
    membership = norgatedata.index_constituent_timeseries(
        sample,
        "Dow Jones Industrial Average",
        format="pandas-dataframe",
    )
    print(membership.tail())


if __name__ == "__main__":
    main()
