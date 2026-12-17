# Heimdall backend -- FastAPI/uvicorn API + the MCP stdio server (`python -m app.mcp`).
#
# Linux is safe for the *backend*: `norgatedata` is a py3-none-any wheel and its imports are
# lazy (app/data/norgate_feed.py), so nothing at import time needs the Windows-only Norgate
# Data Updater. What stays host-side, deliberately:
#   - the Norgate Data Updater app itself (Windows-only) -- the container reaches it over
#     HTTP via HEIMDALL_NORGATE_API_URL (host.docker.internal:38889); data is fetched per run
#     into memory and discarded (no local market-data cache/database), and
#   - the NDU auto-start helper (scripts/setup/ndu_supervisor.py on the Windows host) and the
#     paper IB Gateway (either the compose `ibgateway` service or a host install).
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
# Legacy helper scripts are shipped for manual diagnostics only; active routes fetch market
# data per run in memory from the host NDU (HEIMDALL_NORGATE_API_URL).
COPY scripts ./scripts
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir -e .

FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=builder /venv /venv
COPY --from=builder /app /app
ENV PATH="/venv/bin:$PATH"

# Non-root runtime user; /app/data holds app-owned state only (settings, strategy/portfolio
# libraries, ledger and run SQLite databases) -- no vendor market data. Compose mounts the
# native backend_data volume here.
RUN useradd --create-home --uid 1000 heimdall \
    && mkdir -p /app/data \
    && chown -R heimdall /app/data
USER heimdall

EXPOSE 8000

# Bind inside the container is 0.0.0.0 (the container network); the compose file only
# publishes 127.0.0.1:8000 on the host, preserving the localhost-only posture.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
