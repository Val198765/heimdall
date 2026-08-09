"""`python -m app.mcp` -- run the Heimdall MCP server over stdio (default transport for
local agents; zero network surface). See docs/MCP.md for client setup."""

from app.mcp.server import main

if __name__ == "__main__":
    main()
