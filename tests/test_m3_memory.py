"""Tests for M3: SQLiteSessionStore, ContextManager, and multi-turn AgentLoop memory."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient

from app.core.agent import AgentLoop
from app.main import app
from app.memory import ContextManager, SQLiteSessionStore
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)


class MemoryTestProvider(BaseProvider):
    """Records incoming message histories to verify multi-turn memory."""

    default_model = "scripted-m3-model"

    def __init__(self, responses: List[ProviderResponse]):
        self._responses = list(responses)
        self.calls: List[List[Dict[str, Any]]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        self.calls.append([dict(m) for m in messages])
        return self._responses.pop(0)


def test_sqlite_session_store_persists_across_restarts(tmp_path: Path):
    db_file = tmp_path / "sessions.db"

    store1 = SQLiteSessionStore(db_path=db_file)
    store1.append_messages(
        "s1",
        [
            {"role": "user", "content": "Hi, I am Somchai"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_current_time", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "name": "get_current_time", "content": "2026-12-10"},
            {"role": "assistant", "content": "Hello Somchai!"},
        ],
    )

    # Simulate server restart with a fresh SQLiteSessionStore instance
    store2 = SQLiteSessionStore(db_path=db_file)
    history = store2.get_history("s1")
    assert len(history) == 4
    assert history[0]["content"] == "Hi, I am Somchai"
    assert history[1]["tool_calls"][0]["function"]["name"] == "get_current_time"
    assert history[2]["role"] == "tool"
    assert history[3]["content"] == "Hello Somchai!"

    sessions = store2.list_sessions()
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "s1"
    assert sessions[0]["message_count"] == 4

    assert store2.clear_session("s1") is True
    assert store2.get_history("s1") == []
    assert store2.clear_session("s1") is False


def test_context_manager_trim_avoids_orphaned_tool_messages():
    ctx = ContextManager(max_history_tokens=30)
    history = [
        {"role": "user", "content": "Turn 1: very long message " + ("x" * 120)},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "calc", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "calc", "content": "42"},
        {"role": "user", "content": "Turn 2"},
        {"role": "assistant", "content": "Done"},
    ]

    trimmed = ctx.trim_history(history, max_tokens=25)
    assert len(trimmed) >= 1
    assert trimmed[0]["role"] != "tool"
    assert trimmed[-1]["content"] == "Done"


def test_context_manager_caps_tool_output_in_agent_loop():
    ctx = ContextManager(max_tool_output_chars=50)
    provider = MemoryTestProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[ToolCall(id="c1", name="big_tool", arguments={})],
                ),
                model="scripted-m3-model",
            ),
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="Summarized."),
                model="scripted-m3-model",
            ),
        ]
    )

    async def big_tool(tc: ToolCall) -> str:
        return "A" * 200

    agent = AgentLoop(
        provider=provider,
        tool_executor=big_tool,
        context_manager=ctx,
        max_steps=3,
    )
    result = asyncio.run(agent.run("Run big tool"))
    tool_obs = result.steps[0].tool_results[0].output
    assert len(tool_obs) < 200
    assert "output truncated" in tool_obs


def test_agent_injects_simulated_workspace_context():
    """Workspace input is isolated fixture data; no real workspace is read."""
    workspace_fixture = "Project: Simulated Orion\nPrimary language: Python\nRule: keep API responses stable."
    provider = MemoryTestProvider(
        [ProviderResponse(message=ProviderMessage(role="assistant", content="Ready."), model="fixture")]
    )
    agent = AgentLoop(provider=provider, workspace_context=workspace_fixture)

    result = asyncio.run(agent.run("What project is this?"))

    assert result.stop_reason == "final_answer"
    system_message = provider.calls[0][0]["content"]
    assert "## Workspace context" in system_message
    assert "Simulated Orion" in system_message
    assert "keep API responses stable" in system_message


def test_workspace_context_obeys_its_token_budget():
    context = ContextManager(system_budget_tokens=8, memory_budget_tokens=4)
    prompt = context.assemble_system_prompt(
        "Core rule", workspace_context="W" * 100, memory="M" * 100
    )

    assert "Core rule" in prompt
    assert "Workspace context" not in prompt
    assert "## Memory" not in prompt


def test_agent_summarizes_old_history_before_assembling_context():
    provider = MemoryTestProvider(
        [
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="The saved preference is concise."),
                model="fixture",
            ),
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="I will keep it concise."),
                model="fixture",
            ),
        ]
    )
    context = ContextManager(max_history_tokens=80, summarize_threshold_tokens=80)
    history = [
        {"role": "user", "content": "Please remember my preference: concise answers. " + "old " * 120},
        {"role": "assistant", "content": "I will remember that preference."},
        {"role": "user", "content": "A more recent question."},
        {"role": "assistant", "content": "A recent answer."},
    ]
    agent = AgentLoop(provider=provider, context_manager=context)

    result = asyncio.run(agent.run("What style should you use?", history=history))

    assert result.stop_reason == "final_answer"
    summary_call = provider.calls[0]
    assert summary_call[0]["role"] == "system"
    assert "Summarize prior conversation" in summary_call[0]["content"]
    final_call = provider.calls[1]
    assert "Earlier conversation" in final_call[0]["content"]
    assert "The saved preference is concise." in final_call[0]["content"]
    assert final_call[-1]["content"] == "What style should you use?"


def test_multi_turn_agent_loop_with_session_store(tmp_path: Path):
    store = SQLiteSessionStore(db_path=tmp_path / "multi.db")
    ctx = ContextManager(max_history_tokens=4000)

    # Turn 1
    p1 = MemoryTestProvider(
        [ProviderResponse(message=ProviderMessage(role="assistant", content="Nice to meet you, Somchai!"), model="m3")]
    )
    agent1 = AgentLoop(provider=p1, context_manager=ctx)
    h1 = ctx.trim_history(store.get_history("user-1"))
    r1 = asyncio.run(agent1.run("My name is Somchai.", history=h1))
    store.append_messages("user-1", r1.messages[1 + len(h1) :])

    # Turn 2
    p2 = MemoryTestProvider(
        [ProviderResponse(message=ProviderMessage(role="assistant", content="Your name is Somchai."), model="m3")]
    )
    agent2 = AgentLoop(provider=p2, context_manager=ctx)
    h2 = ctx.trim_history(store.get_history("user-1"))
    r2 = asyncio.run(agent2.run("What is my name?", history=h2))
    store.append_messages("user-1", r2.messages[1 + len(h2) :])

    # Verify Turn 2 saw Turn 1 in its prompt messages
    sent_roles_and_contents = [(m["role"], m.get("content")) for m in p2.calls[0]]
    assert ("user", "My name is Somchai.") in sent_roles_and_contents
    assert ("assistant", "Nice to meet you, Somchai!") in sent_roles_and_contents
    assert sent_roles_and_contents[-1] == ("user", "What is my name?")
    assert len(store.get_history("user-1")) == 4


def test_fastapi_session_routes_registered():
    client = TestClient(app)
    resp = client.get("/api/agent/sessions")
    assert resp.status_code == 200
    assert "sessions" in resp.json()

    resp_missing = client.delete("/api/agent/sessions/does-not-exist-xyz")
    assert resp_missing.status_code == 404
