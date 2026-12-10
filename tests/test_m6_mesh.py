"""Tests for M6: AgentMeshRegistry, DelegateTaskTool, and Multi-Agent context isolation."""
import asyncio
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient
import pytest

from app.core.agent import AgentLoop
from app.main import app
from app.mesh import (
    AgentMeshRegistry,
    AgentProfile,
    DelegateTaskTool,
    create_default_mesh,
)
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)
from app.tools import create_default_registry


class MeshScriptedProvider(BaseProvider):
    """Records tools & messages per call to verify subagent isolation."""

    default_model = "scripted-m6-model"

    def __init__(self, responses: List[ProviderResponse]):
        self._responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        self.calls.append(
            {
                "messages": [dict(m) for m in messages],
                "tool_names": [t["function"]["name"] for t in (tools or [])],
            }
        )
        return self._responses.pop(0)


def test_mesh_registry_and_default_profiles():
    mesh = create_default_mesh()
    names = {p.name for p in mesh.list_profiles()}
    assert names == {"researcher", "math_analyst"}

    with pytest.raises(ValueError, match="already registered"):
        mesh.register(
            AgentProfile(
                name="researcher",
                description="dup",
                system_prompt="dup",
            )
        )


def test_coordinator_delegates_to_isolated_specialist():
    registry = create_default_registry()
    mesh = create_default_mesh()

    # Sequence of LLM calls:
    # 1. Coordinator decides to delegate "15 * 3" to math_analyst
    # 2. Subagent (math_analyst) calls calculator("15 * 3")
    # 3. Subagent (math_analyst) returns "45"
    # 4. Coordinator receives subagent output and gives final answer
    provider = MeshScriptedProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="coord_1",
                            name="delegate_task",
                            arguments={
                                "specialist": "math_analyst",
                                "task": "Calculate 15 * 3",
                            },
                        )
                    ],
                ),
                model="scripted-m6-model",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="sub_1",
                            name="calculator",
                            arguments={"expression": "15 * 3"},
                        )
                    ],
                ),
                model="scripted-m6-model",
            ),
            ProviderResponse(
                message=ProviderMessage(role="assistant", content="The answer is 45."),
                model="scripted-m6-model",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant", content="According to math_analyst, 15 * 3 = 45."
                ),
                model="scripted-m6-model",
            ),
        ]
    )

    registry.register(
        DelegateTaskTool(
            provider=provider,
            tool_registry=registry,
            mesh_registry=mesh,
        )
    )

    coordinator = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        max_steps=5,
    )
    result = asyncio.run(coordinator.run("Use math_analyst to compute 15 * 3"))

    assert result.stop_reason == "final_answer"
    assert "45" in result.answer

    # Verify subagent (call index 1) ONLY saw calculator tool and isolated system/user prompt
    sub_call = provider.calls[1]
    assert sub_call["tool_names"] == ["calculator"]
    assert "Math Analyst Specialist" in sub_call["messages"][0]["content"]
    assert sub_call["messages"][1]["content"] == "Calculate 15 * 3"


def test_delegate_unknown_specialist_and_depth_guard():
    registry = create_default_registry()
    mesh = create_default_mesh()
    provider = MeshScriptedProvider([])

    tool = DelegateTaskTool(
        provider=provider,
        tool_registry=registry,
        mesh_registry=mesh,
        current_depth=0,
        max_depth=1,
    )
    err_unknown = asyncio.run(tool.run(specialist="ghost", task="do something"))
    assert "unknown specialist 'ghost'" in err_unknown

    deep_tool = DelegateTaskTool(
        provider=provider,
        tool_registry=registry,
        mesh_registry=mesh,
        current_depth=1,
        max_depth=1,
    )
    err_depth = asyncio.run(deep_tool.run(specialist="math_analyst", task="1+1"))
    assert "max delegation depth reached" in err_depth


def test_fastapi_mesh_endpoint():
    client = TestClient(app)
    resp = client.get("/api/agent/mesh")
    assert resp.status_code == 200
    data = resp.json()
    names = {s["name"] for s in data["specialists"]}
    assert names == {"researcher", "math_analyst"}
