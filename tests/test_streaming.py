"""Tests for live SSE event streaming (AgentLoop.run_stream and /api/agent/run/stream)."""
import asyncio
import json
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient

from app.core.agent import AgentLoop
from app.core.types import AgentEvent
from app.main import app
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)
from app.security import RiskLevel, SecurityPolicy
from app.tools import create_default_registry


class ScriptedStreamProvider(BaseProvider):
    """Deterministic provider for testing live event streaming."""

    default_model = "scripted-stream-model"

    def __init__(self, responses: List[ProviderResponse]):
        self._responses = list(responses)

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        return self._responses.pop(0)


def test_agent_event_to_sse_format():
    ev = AgentEvent(event="tool_call", step_number=1, data={"name": "calculator"})
    sse = ev.to_sse()
    assert sse.startswith("event: tool_call\ndata: ")
    assert sse.endswith("\n\n")
    payload = json.loads(sse.split("data: ", 1)[1].strip())
    assert payload["event"] == "tool_call"
    assert payload["step_number"] == 1
    assert payload["data"]["name"] == "calculator"


def test_agent_loop_run_stream_emits_live_events():
    registry = create_default_registry()
    provider = ScriptedStreamProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="c1",
                            name="calculator",
                            arguments={"expression": "6 * 7"},
                        )
                    ],
                ),
                model="scripted-stream-model",
            ),
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="42"),
                model="scripted-stream-model",
            ),
        ]
    )

    agent = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        max_steps=5,
    )

    async def collect():
        events: List[AgentEvent] = []
        async for ev in agent.run_stream("What is 6 * 7?"):
            events.append(ev)
        return events

    events = asyncio.run(collect())
    names = [e.event for e in events]
    assert names == [
        "run_started",
        "step_started",
        "tool_call",
        "tool_result",
        "step_started",
        "final_answer",
    ]
    assert events[2].data["name"] == "calculator"
    assert events[3].data["output"] == "42"
    assert events[-1].data["answer"] == "42"


def test_agent_loop_run_stream_emits_awaiting_approval():
    registry = create_default_registry()
    provider = ScriptedStreamProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="c_write",
                            name="write_file",
                            arguments={"path": "x.txt", "content": "hi"},
                        )
                    ],
                ),
                model="scripted-stream-model",
            )
        ]
    )
    agent = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        security_policy=SecurityPolicy(),
        tool_risk_lookup=lambda n: registry.get(n).risk_level if registry.get(n) else RiskLevel.READ_ONLY,
    )

    async def collect():
        return [ev async for ev in agent.run_stream("Write x.txt")]

    events = asyncio.run(collect())
    assert [e.event for e in events] == [
        "run_started",
        "step_started",
        "awaiting_approval",
    ]
    assert events[-1].data["pending_tool_calls"][0]["name"] == "write_file"


def test_fastapi_stream_endpoint_registered_and_streams(monkeypatch):
    class MockBedrock:
        default_model = "mock-model"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def complete(self, messages, tools=None, model=None, **kwargs):
            return ProviderResponse(
                message=ProviderMessage(role="assistant", content="Live OK"),
                model="mock-model",
            )

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", MockBedrock)

    client = TestClient(app)
    with client.stream("POST", "/api/agent/run/stream", json={"prompt": "Hi"}) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        body = "".join(resp.iter_text())

    assert "event: run_started" in body
    assert "event: step_started" in body
    assert "event: final_answer" in body
    assert "Live OK" in body
