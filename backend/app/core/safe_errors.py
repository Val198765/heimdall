"""Client-safe error handling.

Strategy-code and broker errors are genuinely useful to the operator -- the API surfaces them
and the tests pin that behavior -- but engine/data/broker exception text can embed absolute
filesystem paths (e.g. a `pandas.read_parquet` failure names the exact `.parquet` file on the
host). `safe_error_message` keeps the operator's message but strips path-shaped tokens, and
logs the full traceback server-side first so nothing is lost for debugging.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

# Windows drive paths ("C:\...", "C:/...") and UNC roots ("\\server\share").
_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s\"'`;<>()]*|\\\\[^\s\"'`;<>()]*")
# POSIX absolute paths ("/backend/data/cache/..."). Requires a real path segment before a
# slash so plain text like "N/A", "1/2", or "a / b" is never mangled.
_POSIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:[A-Za-z0-9_.-]+[\\/])[^\s\"'`;<>()]*")


def sanitize_error_message(message: str) -> str:
    """Replace path-shaped tokens in `message` with ``<path>``; anything else is kept."""
    if not message:
        return message
    msg = _WINDOWS_PATH_RE.sub("<path>", message)
    return _POSIX_PATH_RE.sub("<path>", msg)


def safe_error_message(exc: Exception, context: str = "") -> str:
    """Log the full exception (with traceback) server-side, return a path-sanitized message.

    Must be called from inside an ``except`` block. `context` is a short human label for the
    operation that failed, used only in the server log line.
    """
    logger.exception("Error%s: %s", f" in {context}" if context else "", exc)
    return sanitize_error_message(str(exc))
