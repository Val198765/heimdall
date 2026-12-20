"""Tests for the in-app assistant loop (`POST /api/agent/chat`). The LLM call is
monkeypatched (`agent._complete`), so the loop logic -- tool-schema generation, tool
execution against the real registries, trace building, round cap, concurrency guard -- is
verified hermetically with no network and no API key."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import agent as agent_mod
from app.core import strategy_store
from app.core.config import settings


@pytest.fixture
def agent_enabled(monkeypatch):
    monkeypatch.setattr(settings, "agent_api_key", "test-key")
    return agent_mod


def _tool_call_message(name: str, args: dict, call_id: str = "call_1") -> dict:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": agent_mod.json.dumps(args)},
            }
        ],
    }


def test_chat_refused_without_api_key(client: TestClient, agent_enabled, monkeypatch):
    # The agent_enabled fixture set a key; clear it to exercise the disabled path.
    monkeypatch.setattr(settings, "agent_api_key", "")
    resp = client.post("/api/agent/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    body = resp.json()
    assert body["ok"] is False
    assert "not configured" in body["error"]


def test_chat_runs_tool_then_answers(
    client: TestClient, agent_enabled, monkeypatch, tmp_path
):
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    calls: list[tuple] = []

    def fake_complete(messages, tools):
        calls.append((messages, tools))
        # First round: ask for list_strategies. Second round: final answer.
        if len(calls) == 1:
            return {"choices": [{"message": _tool_call_message("list_strategies", {})}]}
        return {"choices": [{"message": {"role": "assistant", "content": "2 symbols cached."}}]}

    monkeypatch.setattr(agent_mod, "_complete", fake_complete)

    resp = client.post(
        "/api/agent/chat", json={"messages": [{"role": "user", "content": "list strategies"}]}
    )
    body = resp.json()
    assert body["ok"] is True
    assert body["message"] == "2 symbols cached."

    # The trace shows the executed tool and its real result.
    assert len(body["trace"]) == 1
    assert body["trace"][0]["tool"] == "list_strategies"
    assert body["trace"][0]["result"] == '{"strategies": []}'

    # The tool schema sent to the LLM included the registry with proper types.
    schemas = {s["function"]["name"]: s for s in calls[0][1]}
    assert "list_strategies" in schemas
    assert schemas["list_strategies"]["function"]["parameters"]["required"] == []
    assert "run_accounting_backtest" in schemas


def test_chat_surfaces_tool_failure(client: TestClient, agent_enabled, monkeypatch):
    calls = {"n": 0}

    def fake_complete(messages, tools):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"choices": [{"message": _tool_call_message("not_a_tool", {})}]}
        return {"choices": [{"message": {"role": "assistant", "content": "done"}}]}

    monkeypatch.setattr(agent_mod, "_complete", fake_complete)

    resp = client.post(
        "/api/agent/chat", json={"messages": [{"role": "user", "content": "go"}]}
    )
    body = resp.json()
    assert body["ok"] is True
    assert "Unknown tool" in body["trace"][0]["result"]


def test_chat_round_cap_refused(client: TestClient, agent_enabled, monkeypatch):
    def fake_complete(messages, tools):
        # Never answers without a tool call -- the loop must hit the cap and stop.
        return {"choices": [{"message": _tool_call_message("list_strategies", {})}]}

    monkeypatch.setattr(agent_mod, "_complete", fake_complete)

    resp = client.post(
        "/api/agent/chat", json={"messages": [{"role": "user", "content": "loop"}]}
    )
    body = resp.json()
    assert body["ok"] is False
    assert "exceeded" in body["error"]
    assert len(body["trace"]) == agent_mod.MAX_AGENT_ROUNDS


def test_chat_refuses_concurrent_run(client: TestClient, agent_enabled, monkeypatch):
    def fake_complete(messages, tools):
        return {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}

    monkeypatch.setattr(agent_mod, "_complete", fake_complete)

    # Hold the loop lock as if another run were in flight.
    assert agent_mod._chat_lock.acquire(blocking=False)
    try:
        resp = client.post(
            "/api/agent/chat", json={"messages": [{"role": "user", "content": "hi"}]}
        )
        body = resp.json()
        assert body["ok"] is False
        assert "already in progress" in body["error"]
    finally:
        agent_mod._chat_lock.release()


def test_chat_rejects_invalid_messages(client: TestClient, agent_enabled):
    resp = client.post("/api/agent/chat", json={"messages": []})
    assert resp.json()["ok"] is False

    resp = client.post("/api/agent/chat", json={"messages": [{"role": "system", "content": "x"}]})
    assert resp.json()["ok"] is False


def test_chat_live_tools_respect_the_flag(client: TestClient, agent_enabled, monkeypatch):
    """Without HEIMDALL_MCP_ENABLE_LIVE_TOOLS the LLM must NOT see preview_rebalance."""
    captured: list[dict] = []

    def fake_complete(messages, tools):
        captured.extend(tools)
        return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    monkeypatch.setattr(agent_mod, "_complete", fake_complete)
    client.post("/api/agent/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    names = {s["function"]["name"] for s in captured}
    assert "preview_rebalance" not in names
    assert "submit_rebalance" not in names


def test_agent_provider_prefers_persisted_settings(agent_enabled, monkeypatch, tmp_path):
    """Settings-page fields (settings.json) override the HEIMDALL_AGENT_* env defaults, so the
    assistant can be pointed at any OpenAI-compatible endpoint without env files."""
    from app.core import settings_store

    settings_path = tmp_path / "settings.json"
    settings_path.write_text(agent_mod.json.dumps({
        "agent_api_key": "persisted-key",
        "agent_base_url": "http://localhost:11434/v1",
        "agent_model": "llama3.1",
    }))
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", settings_path)

    provider = agent_mod._agent_provider()
    assert provider == {
        "api_key": "persisted-key",
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.1",
    }


def test_agent_provider_falls_back_to_env(agent_enabled, monkeypatch, tmp_path):
    """Empty persisted fields -> the HEIMDALL_AGENT_* env values."""
    from app.core import settings_store

    monkeypatch.setattr(settings_store, "SETTINGS_PATH", tmp_path / "settings.json")
    provider = agent_mod._agent_provider()
    assert provider["api_key"] == "test-key"
    assert provider["base_url"] == settings.agent_base_url
    assert provider["model"] == settings.agent_model
