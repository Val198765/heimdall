"""Runs broker-touching calls (anything that goes through `IBKRClient`/`ib_async`) on a
dedicated worker thread.

`ib_async.IB.connect()` is a sync wrapper around `asyncio` (`util.run()` does
`loop.run_until_complete(...)`) -- fine when called from a plain thread with no event loop of
its own (e.g. FastAPI's sync-route threadpool, which is why `/live/account` works from the
REST API). The MCP server is different: `FastMCP`/the underlying `mcp` SDK drives tool calls
from a thread that already has a running asyncio event loop (the stdio/streamable-HTTP
transport's own loop), so a nested `run_until_complete` on that same thread raises
`RuntimeError: This event loop is already running` -- asyncio refuses a second loop on a
thread where one is already running, regardless of which loop object it is.

Routing these calls through a plain `ThreadPoolExecutor` worker sidesteps this: that thread has
never run an event loop, so `ib_async`'s internal `run_until_complete` has nothing to collide
with, independent of whatever thread/loop the MCP transport itself happens to use."""

from __future__ import annotations

import concurrent.futures
from typing import Callable, TypeVar

T = TypeVar("T")

_executor = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp-broker")


def run_broker_call(fn: Callable[..., T], *args: object, **kwargs: object) -> T:
    return _executor.submit(fn, *args, **kwargs).result()
