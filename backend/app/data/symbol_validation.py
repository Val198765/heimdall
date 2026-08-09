"""Symbol / index-name validation for the Parquet cache path layer.

User input flows into filenames via `PRICES_DIR / f"{symbol}.parquet"` and
`MEMBERSHIP_DIR / f"{index_symbol}.parquet"` (audit finding §4.1 / Phase F #3). A symbol like
`..\\..\\evil` or `../evil` would escape the cache directory and read (or, on a write path,
create) an arbitrary file. These two helpers are the single choke point for that: reject
anything that could escape the path, allow the character sets Norgate actually uses.

- `validate_symbol` is **strict** (tickers are alphanumerics plus `.`, `_`, `-` -- "SPY",
  "BRK.B", "MFC.TO").
- `validate_index` is **permissive within safe bounds** -- index *names* genuinely contain
  spaces and punctuation ("S&P 500", "Dow Jones Industrial Average") -- but rejects path
  separators, `..`, control characters, and Windows-reserved filename characters (a `:` in a
  Windows path would turn the first segment into a drive-relative reference).

Both raise `ValueError` with a path-free message; callers surface it like any other
client-input error. The API layer's `safe_error_message` keeps the message and strips paths,
so no exception text ever leaks a filesystem location.
"""

from __future__ import annotations

import re

_MAX_SYMBOL_LEN = 32
_MAX_INDEX_LEN = 120

# Norgate tickers: alphanumerics + `.`, `_`, `-` ("SPY", "BRK.B", "MFC.TO"). No spaces, no
# slashes. A leading dot is tolerated by the regex but `..` is rejected outright, so no
# traversal is possible through the dot either.
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Never allowed in a cache filename: path separators, parent-directory segments, control
# characters, and Windows-reserved filename characters.
_FORBIDDEN_IN_INDEX_RE = re.compile(r"[/\\\x00-\x1f\x7f:?*<>|\"]")


def validate_symbol(symbol: str) -> str:
    """Validate a ticker before it becomes `PRICES_DIR / f"{symbol}.parquet"`. Returns the
    symbol unchanged, or raises `ValueError`."""
    if not isinstance(symbol, str) or not symbol:
        raise ValueError("Symbol must be a non-empty string.")
    if len(symbol) > _MAX_SYMBOL_LEN:
        raise ValueError(f"Symbol {symbol!r} is too long (max {_MAX_SYMBOL_LEN} chars).")
    if ".." in symbol or not _SYMBOL_RE.match(symbol):
        raise ValueError(
            f"Invalid symbol {symbol!r}: only letters, digits, '.', '_' and '-' are allowed "
            "(no '..', no separators)."
        )
    return symbol


def validate_index(index_symbol: str) -> str:
    """Validate an index name before it becomes `MEMBERSHIP_DIR / f"{index_symbol}.parquet"`.
    Permissive about the characters index names genuinely contain (spaces, '&', punctuation)
    but rejects anything that could escape the cache directory. Returns the name unchanged,
    or raises `ValueError`."""
    if not isinstance(index_symbol, str) or not index_symbol:
        raise ValueError("Index name must be a non-empty string.")
    if len(index_symbol) > _MAX_INDEX_LEN:
        raise ValueError(f"Index name {index_symbol!r} is too long (max {_MAX_INDEX_LEN} chars).")
    if ".." in index_symbol or _FORBIDDEN_IN_INDEX_RE.search(index_symbol):
        raise ValueError(
            f"Invalid index name {index_symbol!r}: contains path separators, '..', or "
            "unsupported characters."
        )
    return index_symbol
