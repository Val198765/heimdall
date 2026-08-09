"""One-time migration: consolidate an existing one-file-per-symbol price cache (`PRICES_DIR`)
into the single `PRICES_CONSOLIDATED_PATH` file `sync_norgate_cache.py` now maintains -- see
docs/ENGINE_ISSUES.md §12. Not required before the next scheduled sync (`sync_prices` already
migrates any legacy per-symbol file the first time it touches that symbol), but running this
once gets the read-side speedup immediately instead of waiting on however many symbols the next
sync run happens to touch. Pure local file consolidation -- no Norgate/network calls.

Run with: .venv/Scripts/python scripts/migrate_price_cache.py
"""

from __future__ import annotations

import sys
import time

import pandas as pd

from app.data.cache_feed import PRICES_DIR, write_prices_consolidated


def main() -> None:
    files = sorted(PRICES_DIR.glob("*.parquet"))
    print(f"Found {len(files)} legacy per-symbol files under {PRICES_DIR}")
    if not files:
        print("Nothing to migrate.")
        return

    t0 = time.perf_counter()
    frames: dict[str, pd.DataFrame] = {}
    errors = 0
    for i, path in enumerate(files, start=1):
        try:
            frames[path.stem] = pd.read_parquet(path)
        except Exception as exc:  # noqa: BLE001 - one bad file shouldn't abort the migration
            print(f"  skipping {path.name}: {exc}")
            errors += 1
        if i % 1000 == 0:
            print(f"  ...read {i}/{len(files)}")
    t1 = time.perf_counter()
    print(f"Read {len(frames)} symbols ({errors} errors) in {t1 - t0:.1f}s")

    write_prices_consolidated(frames)
    t2 = time.perf_counter()
    print(f"Wrote consolidated cache in {t2 - t1:.1f}s")
    print(f"Total: {t2 - t0:.1f}s")


if __name__ == "__main__":
    sys.exit(main())
