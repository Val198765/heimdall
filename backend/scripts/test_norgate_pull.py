"""Smoke test: pull a small slice of real Norgate EOD data via the norgatedata library.

Run with: .venv/Scripts/python scripts/test_norgate_pull.py
"""

from __future__ import annotations

import norgatedata

SYMBOL = "SPY"


def main() -> None:
    print(f"norgatedata connected: {norgatedata.status()}")

    print(f"first quoted date: {norgatedata.first_quoted_date(SYMBOL)}")
    print(f"last quoted date: {norgatedata.last_quoted_date(SYMBOL)}")

    df = norgatedata.price_timeseries(
        SYMBOL,
        start_date="2024-08-01",
        end_date="2024-08-15",
        format="pandas-dataframe",
    )
    print(f"\n{SYMBOL} bars:")
    print(df)

    constituents = norgatedata.index_constituent_timeseries(
        SYMBOL,
        "S&P 500",
        format="pandas-dataframe",
    ) if hasattr(norgatedata, "index_constituent_timeseries") else None
    if constituents is not None:
        print(f"\n{SYMBOL} in S&P 500 (membership flag, tail):")
        print(constituents.tail())


if __name__ == "__main__":
    main()
