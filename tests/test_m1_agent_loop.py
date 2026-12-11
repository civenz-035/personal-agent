"""Tests for M1: Provider abstraction and AgentLoop."""
import asyncio
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient

from app.core.agent import AgentLoop
from app.main import app
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)


class ScriptedProvider(BaseProvider):
    """Deterministic provider for testing AgentLoop state transitions."""

    default_model = "scripted-test-model"

    def __init__(self, responses: List[ProviderResponse]):
        self._responses = list(responses)
        self.recorded_messages: List[List[Dict[str, Any]]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        # Snapshot messages passed at each step
        self.recorded_messages.append([dict(m) for m in messages])
        if not self._responses:
            raise RuntimeError("ScriptedProvider ran out of responses")
        return self._responses.pop(0)


def test_agent_loop_direct_answer():
    provider = ScriptedProvider(
        [
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="Hello!"),
                model="scripted-test-model",
                finish_reason="stop",
            )
        ]
    )
    agent = AgentLoop(provider=provider, max_steps=5)
    result = asyncio.run(agent.run("Hi"))

    assert result.stop_reason == "final_answer"
    assert result.total_steps == 1
    assert result.answer == "Hello!"
    assert len(result.steps) == 1


def test_agent_loop_multi_step_tool_call():
    provider = ScriptedProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(id="call_1", name="add", arguments={"a": 2, "b": 3})
                    ],
                ),
                model="scripted-test-model",
                finish_reason="tool_calls",
            ),
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="The sum is 5."),
                model="scripted-test-model",
                finish_reason="stop",
            ),
        ]
    )

    async def fake_executor(tc: ToolCall) -> str:
        if tc.name == "add":
            return str(tc.arguments["a"] + tc.arguments["b"])
        raise ValueError(f"Unknown tool: {tc.name}")

    agent = AgentLoop(provider=provider, max_steps=5, tool_executor=fake_executor)
    result = asyncio.run(agent.run("What is 2 + 3?"))

    assert result.stop_reason == "final_answer"
    assert result.total_steps == 2
    assert result.answer == "The sum is 5."
    assert result.steps[0].tool_results[0].output == "5"
    assert result.steps[0].tool_results[0].is_error is False
    # Verify tool observation was fed back into step 2 messages
    step2_msgs = provider.recorded_messages[1]
    assert step2_msgs[-1]["role"] == "tool"
    assert step2_msgs[-1]["tool_call_id"] == "call_1"
    assert step2_msgs[-1]["content"] == "5"


def test_agent_loop_respects_max_steps():
    infinite_tool_call = ProviderResponse(
        message=ProviderMessage(
            role="assistant",
            content=None,
            tool_calls=[ToolCall(id="call_loop", name="ping", arguments={})],
        ),
        model="scripted-test-model",
        finish_reason="tool_calls",
    )
    provider = ScriptedProvider([infinite_tool_call, infinite_tool_call, infinite_tool_call])

    async def ping_executor(tc: ToolCall) -> str:
        return "pong"

    agent = AgentLoop(provider=provider, max_steps=3, tool_executor=ping_executor)
    result = asyncio.run(agent.run("Keep pinging"))

    assert result.stop_reason == "max_steps"
    assert result.total_steps == 3
    assert len(result.steps) == 3


def test_agent_loop_handles_tool_exception_gracefully():
    provider = ScriptedProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[ToolCall(id="call_err", name="boom", arguments={})],
                ),
                model="scripted-test-model",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant", content="Tool failed, handled gracefully."
                ),
                model="scripted-test-model",
            ),
        ]
    )

    async def failing_executor(tc: ToolCall) -> str:
        raise RuntimeError("disk offline")

    agent = AgentLoop(provider=provider, max_steps=4, tool_executor=failing_executor)
    result = asyncio.run(agent.run("Run boom"))

    assert result.stop_reason == "final_answer"
    assert result.steps[0].tool_results[0].is_error is True
    assert "disk offline" in result.steps[0].tool_results[0].output


def test_tool_call_parsing_variants():
    tc_json = ToolCall.from_openai_tool_call(
        {"id": "1", "function": {"name": "search", "arguments": '{"q": "test"}'}}
    )
    assert tc_json.arguments == {"q": "test"}

    tc_bad = ToolCall.from_openai_tool_call(
        {"id": "2", "function": {"name": "search", "arguments": "{bad json"}}
    )
    assert "_raw_invalid_json" in tc_bad.arguments


def test_fastapi_health_and_agent_route_registered():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    route_paths = {getattr(route, "path", None) for route in app.routes}
    assert "/api/agent/run" in route_paths
    assert "/api/chat" in route_paths
