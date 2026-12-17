"""Agent-facing endpoints for the two-step live path (docs/AUDIT_PLAN.md §6.4 Path A).

The safety model: an agent (via MCP or the in-app /assistant loop) can *stage* a live
rebalance with `preview_rebalance` -- which writes a pending action and never places an order --
but only a human click here executes it. This module is that human side:

- `GET  /agent/pending`              -- what's staged, awaiting confirmation
- `POST /agent/confirm`              -- execute a pending action (exactly once, see below)
- `POST /agent/pending/{id}/cancel`  -- dismiss a pending action without trading
- `POST /agent/chat`                 -- the in-app /assistant loop (see "Agent chat" below)

`confirm` is race-safe: it atomically *claims* the action (pending -> confirming) *before*
submitting, so two racing confirm requests (double-click, retried POST) can never both
place orders. The submission itself reuses the exact same fresh-compute path as the REST
`/live/portfolios/{id}/rebalance` endpoint (`api/live._execute_submission`), and only a
successful submission transitions the action to `confirmed` -- a failed one is released back
to `pending` for the human to retry.
"""

from __future__ import annotations

import inspect
import json
import logging
import threading
import types
import urllib.error
import urllib.request
from typing import Any, Callable, Union, get_args, get_origin, get_type_hints

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.live import RebalanceResponse, _execute_submission, _prepare_rebalance
from app.core import pending_actions_store, settings_store
from app.core.config import settings
from app.mcp import tools_read
from app.mcp.tools_live import LIVE_TOOLS
from app.mcp.tools_write import WRITE_TOOLS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent", tags=["agent"])


class PendingActionsResponse(BaseModel):
    ok: bool
    pending_actions: list[dict] = []
    error: str | None = None


class ConfirmRequest(BaseModel):
    pending_action_id: str


class ConfirmResponse(RebalanceResponse):
    pending_action_id: str = ""
    pending_status: str = ""


class CancelResponse(BaseModel):
    ok: bool
    cancelled: bool = False
    error: str | None = None


@router.get("/pending", response_model=PendingActionsResponse)
def list_pending_actions() -> PendingActionsResponse:
    """Every staged action still awaiting a human, newest first, with an `expired` flag the UI
    can use to grey out stale previews (the confirm endpoint refuses them regardless)."""
    actions = []
    for action in pending_actions_store.list_pending_actions(status="pending"):
        item = action.model_dump(mode="json")
        item["expired"] = pending_actions_store.is_expired(action)
        actions.append(item)
    return PendingActionsResponse(ok=True, pending_actions=actions)


@router.post("/confirm", response_model=ConfirmResponse)
def confirm_pending_action(request: ConfirmRequest) -> ConfirmResponse:
    """The human click. Executes the staged rebalance -- freshly recomputed at confirm time, so
    what gets submitted reflects the account's state *now*, not when the agent previewed it --
    and records the submission in the blotter. Exactly-once: a retried confirm for the same
    pending action id is refused (the action is atomically claimed before submission)."""
    action = pending_actions_store.get_pending_action(request.pending_action_id)
    if action is None:
        return ConfirmResponse(
            ok=False,
            error=f"No pending action with id {request.pending_action_id!r}.",
            pending_action_id=request.pending_action_id,
        )
    if action.status != "pending":
        return ConfirmResponse(
            ok=False,
            error=f"Pending action is already {action.status} -- refusing to re-execute.",
            pending_action_id=action.id,
            pending_status=action.status,
        )
    if pending_actions_store.is_expired(action):
        return ConfirmResponse(
            ok=False,
            error="Pending action has expired -- run preview_rebalance again to re-stage it.",
            pending_action_id=action.id,
            pending_status="expired",
        )

    # Atomic claim: only the claimant may submit for this action id. Two racing confirms
    # can't both pass this (see core/pending_actions_store.claim_pending_action).
    claimed = pending_actions_store.claim_pending_action(action.id)
    if claimed is None:
        return ConfirmResponse(
            ok=False,
            error=(
                "Pending action is already being confirmed or has expired -- "
                "if a previous confirm crashed mid-flight, retry in a few minutes "
                "(stale claims are reclaimed automatically)."
            ),
            pending_action_id=action.id,
            pending_status="confirming",
        )

    try:
        prepared = _prepare_rebalance(
            action.portfolio_id, action.min_cash_pct, action.max_gross_leverage
        )
        if isinstance(prepared, RebalanceResponse):
            # Nothing was submitted -- release the claim so the human can retry after fixing
            # whatever the error was.
            pending_actions_store.release_pending_action(action.id)
            return ConfirmResponse(
                ok=False, error=prepared.error,
                pending_action_id=action.id, pending_status="pending",
            )
        result = _execute_submission(
            action.portfolio_id, prepared.target_weights, prepared.prices,
            prepared.min_cash_pct, prepared.max_gross_leverage, prepared.rebalance_frequency,
            idempotency_key=action.idempotency_key or action.id,
            contract_multipliers=prepared.contract_multipliers,
            asset_classes=prepared.asset_classes,
            signal_date=prepared.signal_date,
        )
        if result.ok:
            confirmed = pending_actions_store.complete_pending_action(
                action.id, result=result.model_dump(mode="json")
            )
            pending_status = confirmed.status if confirmed else "confirmed"
        else:
            # Submission failed (e.g. broker error). Release back to pending for a retry --
            # and warn that a failure mid-submit may have placed some legs, so the human
            # should check the blotter / Outstanding Orders before retrying.
            pending_actions_store.release_pending_action(action.id)
            pending_status = "pending"
            result = result.model_copy(update={
                "error": (
                    (result.error or "Submission failed.")
                    + " The action was released for retry. If the failure happened mid-submit, "
                    "check the blotter / Outstanding Orders before confirming again."
                )
            })

        return ConfirmResponse(
            **result.model_dump(mode="json"),
            pending_action_id=action.id,
            pending_status=pending_status,
        )
    except Exception:  # noqa: BLE001 - never strand a claim on an unexpected error
        # Unexpected failure (e.g. a bug or disk error). Release the claim so the action is
        # not stuck in "confirming"; the human can retry after the stale-claim grace if a
        # partial submission occurred (see store docstring).
        pending_actions_store.release_pending_action(action.id)
        raise


@router.post("/pending/{action_id}/cancel", response_model=CancelResponse)
def cancel_pending_action(action_id: str) -> CancelResponse:
    """Dismisses a staged action without trading anything. Only `pending` actions can be
    cancelled -- one already claimed (in-flight) or confirmed is refused."""
    action = pending_actions_store.get_pending_action(action_id)
    if action is None:
        return CancelResponse(ok=False, error=f"No pending action with id {action_id!r}.")
    if action.status != "pending":
        return CancelResponse(
            ok=False,
            error=f"Pending action is already {action.status} -- nothing to cancel.",
        )
    cancelled = pending_actions_store.cancel_pending_action(action_id)
    if cancelled is None:
        return CancelResponse(ok=False, error="Pending action could not be cancelled.")
    return CancelResponse(ok=True, cancelled=True)


# ---------------------------------------------------------------------------
# Agent chat (docs/AUDIT_PLAN.md §6.4 Path A): the /assistant panel runs an agent loop
# against the *same tool callables* MCP exposes -- no MCP protocol, no network surface beyond
# the app itself. Only the LLM call goes out (OpenAI-compatible chat completions). Tool
# gating is shared with MCP, so an LLM can reach write/live tools only when the operator has
# enabled those HEIMDALL_MCP_ENABLE_* flags. Crucially, the live tools an LLM can reach stop
# at `preview_rebalance` (stages a pending action) -- there is no order-placing tool at all.
# ---------------------------------------------------------------------------

MAX_AGENT_ROUNDS = 8
# Cap on a tool result echoed back to the model, so one huge payload (e.g. a full backtest
# series) can't blow the context window. The client still gets the full `trace` previews.
_MAX_TOOL_RESULT_CHARS = 4000

AGENT_SYSTEM_PROMPT = (
    "You are Heimdall's in-app assistant for a local quant portfolio terminal. You can read "
    "saved strategies/portfolios, data coverage, settings, run backtests/optimizations and "
    "pull tear sheets. Heavy compute tools (run_backtest / run_portfolio_backtest / "
    "optimize_portfolio) return a job_id immediately -- poll with the matching *_result tool "
    "until it finishes. Reports come back base64-encoded. "
    "CRITICAL SAFETY RULE: you can NEVER place or cancel live orders. The only live action "
    "available to you is preview_rebalance, which STAGES a rebalance as a pending action for "
    "human approval -- after calling it, tell the user to review and confirm it in the Live "
    "Trading page (Pending Confirmations panel). Never claim an order was placed; it was not. "
    "Be concise; cite numbers you actually observed from tool results."
)

# One agent loop at a time, same philosophy as MCP's one-active-compute-job semaphore: a
# second chat while one is running is refused instead of stacking concurrent tool executions.
_chat_lock = threading.Lock()


def _agent_provider() -> dict[str, str]:
    """Resolved provider config: the Settings page's persisted fields (settings.json) override
    the HEIMDALL_AGENT_* env defaults, so the assistant can be pointed at any OpenAI-
    compatible endpoint without touching env files. Returns {api_key, base_url, model}."""
    persisted = settings_store.load_settings()
    return {
        "api_key": persisted.agent_api_key or settings.agent_api_key,
        "base_url": persisted.agent_base_url or settings.agent_base_url,
        "model": persisted.agent_model or settings.agent_model,
    }


def _agent_tools() -> dict[str, Callable[..., Any]]:
    """The tool registry the loop may call -- exactly the MCP registries, gated by the same
    settings flags, so the agent surface can never exceed what the operator enabled."""
    tools: dict[str, Callable[..., Any]] = dict(tools_read.READ_TOOLS)
    if settings.mcp_enable_live_tools:
        tools.update(tools_read.LIVE_READ_TOOLS)
        tools.update(LIVE_TOOLS)
    if settings.mcp_enable_write_tools:
        tools.update(WRITE_TOOLS)
    return tools


_TYPE_SCHEMAS: dict[type, dict] = {
    str: {"type": "string"},
    int: {"type": "integer"},
    float: {"type": "number"},
    bool: {"type": "boolean"},
    dict: {"type": "object"},
}


def _json_schema_for(annotation: Any, default: Any = inspect.Parameter.empty) -> dict:
    """Maps a Python type hint to a minimal JSON schema for the LLM. Handles the string
    annotations in tools_read (resolved by get_type_hints upstream), Optional/X|None, and
    list/dict generics; anything unknown degrades to a string field."""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return {"type": "string"}
    # typing.Optional[X] / X | None -> unwrap to the non-None member.
    if (
        get_origin(annotation) is Union
        or isinstance(annotation, types.UnionType)
    ):
        members = [a for a in get_args(annotation) if a is not type(None)]
        if len(members) == 1:
            return _json_schema_for(members[0], default)
    origin = get_origin(annotation)
    if origin is list:
        items = get_args(annotation)
        return {"type": "array", "items": _json_schema_for(items[0]) if items else {}}
    if annotation is list:
        return {"type": "array"}
    if origin is dict or annotation is dict:
        return {"type": "object"}
    if isinstance(annotation, type) and annotation in _TYPE_SCHEMAS:
        return _TYPE_SCHEMAS[annotation]
    return {"type": "string"}


def _openai_tool_schema(name: str, fn: Callable[..., Any]) -> dict:
    """Builds an OpenAI-style function schema from a tool's signature + docstring (first
    line), mirroring what FastMCP derives for MCP clients."""
    try:
        hints = get_type_hints(fn)
    except Exception:  # noqa: BLE001 - unresolvable annotations degrade gracefully
        hints = {}
    sig = inspect.signature(fn)
    properties: dict[str, dict] = {}
    required: list[str] = []
    for pname, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        properties[pname] = _json_schema_for(
            hints.get(pname, param.annotation), param.default
        )
        if param.default is inspect.Parameter.empty:
            required.append(pname)
    doc = (fn.__doc__ or "").strip().splitlines()[0] if (fn.__doc__ or "").strip() else name
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": doc,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


def _complete(messages: list[dict], tools: list[dict]) -> dict:
    """One OpenAI-compatible chat-completions call. Module-level and monkeypatchable in tests
    so the loop logic is testable without a network or an API key. Provider comes from
    `_agent_provider()` (persisted Settings override -> HEIMDALL_AGENT_* env)."""
    provider = _agent_provider()
    url = provider["base_url"].rstrip("/") + "/chat/completions"
    payload: dict[str, Any] = {"model": provider["model"], "messages": messages, "temperature": 0}
    if tools:
        payload["tools"] = tools
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {provider['api_key']}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _preview_result(result: dict) -> str:
    """Truncated JSON preview of a tool result for the UI's activity trace."""
    text = json.dumps(result)
    return text if len(text) <= 400 else text[:400] + "...<truncated>"


def _run_agent(messages: list[dict]) -> dict:
    """The tool-calling loop: send history + tool schemas to the LLM, execute any requested
    tool calls against the registries, feed results back, until the model answers without
    tool calls (or the round cap is hit). Returns `{ok, message, trace, messages}`."""
    if not _agent_provider()["api_key"]:
        return {
            "ok": False,
            "error": "Assistant is not configured -- set the provider in Settings (or HEIMDALL_AGENT_API_KEY in backend/.env).",
        }
    if not _chat_lock.acquire(blocking=False):
        return {"ok": False, "error": "Another assistant run is already in progress -- wait for it to finish."}

    tools_map = _agent_tools()
    schemas = [_openai_tool_schema(name, fn) for name, fn in sorted(tools_map.items())]
    msgs: list[dict] = [{"role": "system", "content": AGENT_SYSTEM_PROMPT}, *messages]
    trace: list[dict] = []
    try:
        for _ in range(MAX_AGENT_ROUNDS):
            try:
                reply = _complete(msgs, schemas)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:300]
                return {"ok": False, "error": f"LLM call failed ({exc.code}): {body}", "trace": trace}
            except Exception as exc:  # noqa: BLE001 - surface connection errors to the caller
                return {"ok": False, "error": f"LLM call failed: {exc}", "trace": trace}

            choice = reply["choices"][0]["message"]
            if not choice.get("tool_calls"):
                final = {"role": "assistant", "content": choice.get("content") or ""}
                return {
                    "ok": True,
                    "message": final["content"],
                    "trace": trace,
                    "messages": msgs + [final],
                }

            msgs.append({
                "role": "assistant",
                "content": choice.get("content") or "",
                "tool_calls": choice["tool_calls"],
            })
            for tool_call in choice["tool_calls"]:
                name = tool_call["function"]["name"]
                try:
                    args = json.loads(tool_call["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                if name not in tools_map:
                    result = {"error": f"Unknown tool {name!r}."}
                else:
                    try:
                        result = tools_map[name](**args)
                    except Exception as exc:  # noqa: BLE001 - a failing tool is a result, not a crash
                        result = {"error": f"Tool {name} failed: {exc}"}
                trace.append({"tool": name, "args": args, "result": _preview_result(result)})
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "content": json.dumps(result)[:_MAX_TOOL_RESULT_CHARS],
                })
        return {
            "ok": False,
            "error": f"Assistant exceeded {MAX_AGENT_ROUNDS} tool rounds without a final answer.",
            "trace": trace,
        }
    finally:
        _chat_lock.release()


class AgentChatRequest(BaseModel):
    messages: list[dict]


@router.post("/chat")
def agent_chat(request: AgentChatRequest) -> dict:
    """Runs the in-app assistant loop for the /assistant panel. `messages` is the conversation
    so far (at least one user message), each `{role, content}`. The endpoint re-runs the loop
    on every call, so the client can send the full user history each turn and append the
    returned `message` to the display. Returns `{ok, message, trace, messages}` where `trace`
    is the tool-call activity for the UI."""
    valid = [
        m for m in request.messages
        if m.get("role") in ("user", "assistant", "tool") and isinstance(m.get("content"), str)
    ]
    if not valid:
        return {"ok": False, "error": "messages must be a non-empty list of {role, content}."}
    return _run_agent(valid)
