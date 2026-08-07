# Heimdall backend -- FastAPI/uvicorn API + the MCP stdio server (`python -m app.mcp`).
#
# Linux is safe for the *backend*: `norgatedata` is a py3-none-any wheel and its imports are
# lazy (app/data/norgate_feed.py), so nothing at import time needs the Windows-only Norgate
# Data Updater. What stays host-side, deliberately:
#   - the Norgate Data Updater app itself (Windows-only) -- the container reaches it over
#     HTTP via HEIMDALL_NORGATE_API_URL and refreshes the shared ./backend/data cache itself
#     through the shipped scripts/ (auto-sync loop, HEIMDALL_AUTO_SYNC_ENABLED), and
#   - IBKR Gateway/TWS for live trading (reached via HEIMDALL_IBKR_HOST=host.docker.internal).
# Both are documented in docker-compose.yml.
#
# The package MUST be installed editable (pip install -e .), exactly like the documented host
# workflow: every store/feed resolves its data paths from `__file__`
# (`parent.parent.parent / "data"`), which only works when the `app` package lives at the
# project root (/app in the image), not flattened into site-packages. The editable install's
# finder maps `app` -> /app/app, so the runtime stage copies /app from the builder verbatim.

FROM python:3.12-slim AS builder
WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
# Sync scripts are shipped so the container's auto-sync loop can refresh the Parquet cache
# against the host's NDU (HEIMDALL_NORGATE_API_URL) -- they're pure Python over NDU's HTTP
# API, no Windows dependency. See docker-compose.yml's HEIMDALL_AUTO_SYNC_ENABLED comment.
COPY scripts ./scripts
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir -e .

FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=builder /venv /venv
COPY --from=builder /app /app
ENV PATH="/venv/bin:$PATH"

# Non-root runtime user; /app/data is where settings/library JSON + the Parquet cache live
# (gitignored runtime state -- the compose file mounts ./backend/data over it).
RUN useradd --create-home --uid 1000 heimdall \
    && mkdir -p /app/data \
    && chown -R heimdall /app/data
USER heimdall

EXPOSE 8000

# Bind inside the container is 0.0.0.0 (the container network); the compose file only
# publishes 127.0.0.1:8000 on the host, preserving the localhost-only posture.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
