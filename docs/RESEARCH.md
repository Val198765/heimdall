# Research Lab

`/research` is the interactive research workspace (backend `app/research/`, API `/api/research`).

## Data Explorer
- Search bar queries the live Norgate catalog (CA/US equities + delisted if subscribed, futures,
  continuous futures, FX, economic) and index/watchlists. It uses an in-memory, time-bounded
  catalog (rebuilt on restart, never written to disk).
- Selecting a security loads metadata + summary stats (1D/30D/252D return, 60D vol, 30D ADV,
  52W range, dividends), an adjusted-close chart, recent daily bars and dividend/split events.
- Selecting an index shows current constituents and a point-in-time `as_of` view built from
  Norgate `Current & Past` membership flags, plus additions/removals over a chosen date range.

## Notebook
- Jupyter-style cells: code (Monaco editor) and markdown, Run cell / Run all, saved per
  notebook in `backend/data/notebooks.json`.
- Code cells execute server-side with restricted builtins (no file/import/process access) and
  injected `pd`, `np`, `data` and `plot()`. Variables persist across cells in the same
  notebook session (`session_id` in-memory kernel, bounded to 64 sessions).
- `data.bars(symbol, start=, end=, adjusted=)` returns a date-indexed DataFrame with raw OHLC,
  adj_close, volume, dividend, split_factor. `data.index_members(index, as_of=)` returns
  constituents, `data.index_details(...)` returns includes changes, `data.search(q)` searches.
- Last expression / `result` is rendered as a table (DataFrame/Series), chart (`plot(...)`),
  JSON or text. `print()` output is captured.
- Trust model matches the strategy console: single trusted local operator; in-process exec is
  not a hard sandbox against infinite loops/malicious object-graph escapes yet.
