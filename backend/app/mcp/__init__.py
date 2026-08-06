"""MCP (Model Context Protocol) server for Heimdall.

Phase 1 (this package): a read-only server exposing the terminal's data, strategy, backtest,
portfolio, optimization, report, and live-read capabilities to a local MCP client (a coding
assistant or agent) -- thin adapters over the existing API handlers, never engine internals
or new compute paths. See docs/MCP.md and docs/AUDIT_PLAN.md §6 for the full design and the
phasing (write tools and live gating are later phases).

Default transport is **stdio**: a local agent spawns `python -m app.mcp` as a subprocess and
talks over stdin/stdout -- zero network surface. An optional streamable-HTTP mount (gated on
`HEIMDALL_MCP_TOKEN`) is available for remote clients; see `server.build_http_app`.
"""
