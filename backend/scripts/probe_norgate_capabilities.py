"""Probe the local Norgate Data Updater and print what the current subscription/trial exposes.

Read-only: lists databases, watchlists, futures markets/sessions and prints sample metadata for
a few symbols.  Writes nothing to disk and fetches no market-data history beyond the cheap
capability calls.

Run from backend/ on the Windows machine with NDU running:

    .venv\\Scripts\\python scripts\\probe_norgate_capabilities.py
    .venv\\Scripts\\python scripts\\probe_norgate_capabilities.py --sample-symbols RY.TO AAPL ES
"""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-symbols", nargs="*", default=[])
    args = parser.parse_args()

    from app.data.norgate_live_source import NorgateLiveSource

    src = NorgateLiveSource(max_workers=4)
    caps = src.probe_capabilities()
    print(json.dumps(caps, indent=2, default=str))
    if not caps.get("connected"):
        print("\nNDU is not reachable. Start the Norgate Data Updater on this PC and retry.")
        return
    print("\n-- sample instrument metadata --")
    for sym in args.sample_symbols:
        try:
            inst = src.fetch_instrument(sym)
            print(sym, inst)
        except Exception as exc:  # noqa: BLE001 - probe script
            print(sym, "ERROR:", type(exc).__name__, exc)
        try:
            bars = src.fetch_bars(sym, __import__("datetime").date(2025, 1, 1),
                                  __import__("datetime").date.today())
            print(f"  bars rows={len(bars)} cols={list(bars.columns)}")
        except Exception as exc:  # noqa: BLE001
            print(f"  bars ERROR: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
