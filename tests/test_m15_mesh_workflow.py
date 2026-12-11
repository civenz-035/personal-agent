"""Tests for M15: Agent Mesh Multi-Agent Workflow (Parallel Fan-out, Shared State, Subagent Stream)."""
import asyncio
import json
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import pytest

from app.core.types import AgentEvent
from app.main import app
from app.mesh import (
    DelegateParallelTool,
    MeshBlackboard,
    MeshWorkflowRunner,
    SharedStateTool,
    SubagentTaskSpec,
    create_default_mesh,
)
from app.providers.base import BaseProvider, ProviderMessage, ProviderResponse, ToolCall
from app.tools import create_default_registry


class ScriptedMeshProvider(BaseProvider):
    """Thread/task-safe scripted provider keyed by user prompt substring."""

    def __init__(self, routes: Dict[str, List[ProviderResponse]]) -> None:
        self._routes = {k: list(v) for k, v in routes.items()}

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> ProviderResponse:
        user_msg = next(
            (m.get("content", "") for m in messages if m.get("role") == "user"),
            "",
        )
        for key, queue in self._routes.items():
            if key in str(user_msg) and queue:
                return queue.pop(0)
        return ProviderResponse(
            message=ProviderMessage(role="assistant", content="default-done"),
            model="fixture",
        )


def test_mesh_blackboard_and_shared_state_tool():
    bb = MeshBlackboard(initial_state={"project": "personal-agent"})
    tool = SharedStateTool(blackboard=bb, author="researcher-1")

    assert asyncio.run(tool.invoke({"action": "get", "key": "project"})) == "personal-agent"
    assert "Set 'findings'" in asyncio.run(
        tool.invoke({"action": "set", "key": "findings", "value": {"count": 3}})
    )
    listed = json.loads(asyncio.run(tool.invoke({"action": "list"})))
    assert listed == {"project": "personal-agent", "findings": {"count": 3}}
    assert len(bb.history()) == 1
    assert bb.history()[0].author == "researcher-1"


def test_parallel_fan_out_shared_state_and_subagent_stream(tmp_path):
    provider = ScriptedMeshProvider(
        {
            "Compute 6 * 7": [
                ProviderResponse(
                    message=ProviderMessage(
                        role="assistant",
                        content=None,
                        tool_calls=[
                            ToolCall(
                                id="tc_state_1",
                                name="mesh_state",
                                arguments={"action": "set", "key": "math_val", "value": 42},
                            )
                        ],
                    ),
                    model="fixture",
                ),
                ProviderResponse(
                    message=ProviderMessage(role="assistant", content="42"),
                    model="fixture",
                ),
            ],
            "Check time": [
                ProviderResponse(
                    message=ProviderMessage(role="assistant", content="Checked."),
                    model="fixture",
                )
            ],
        }
    )

    blackboard = MeshBlackboard()
    runner = MeshWorkflowRunner(
        provider=provider,
        tool_registry=create_default_registry(workspace_root=tmp_path),
        mesh_registry=create_default_mesh(),
        blackboard=blackboard,
    )

    events: List[tuple] = []

    async def _on_event(label: str, ev: AgentEvent) -> None:
        events.append((label, ev.event))

    outcomes = asyncio.run(
        runner.run_parallel(
            [
                SubagentTaskSpec(specialist="math_analyst", task="Compute 6 * 7", label="calc"),
                SubagentTaskSpec(specialist="researcher", task="Check time", label="res"),
                SubagentTaskSpec(specialist="nonexistent", task="Fail gracefully", label="bad"),
            ],
            concurrency=2,
            on_subagent_event=_on_event,
        )
    )

    by_label = {o.label: o for o in outcomes}
    assert by_label["calc"].answer == "42"
    assert by_label["res"].answer == "Checked."
    assert by_label["bad"].stop_reason == "error"
    assert "unknown specialist" in (by_label["bad"].error or "").lower()
    assert blackboard.get("math_val") == 42
    assert any(label == "calc" and ev_name == "tool_call" for label, ev_name in events)
    assert any(label == "res" and ev_name == "final_answer" for label, ev_name in events)


def test_delegate_parallel_tool(tmp_path):
    provider = ScriptedMeshProvider(
        {
            "Task A": [ProviderResponse(message=ProviderMessage(role="assistant", content="Ans A"), model="fixture")],
            "Task B": [ProviderResponse(message=ProviderMessage(role="assistant", content="Ans B"), model="fixture")],
        }
    )
    bb = MeshBlackboard(initial_state={"seed": 1})
    tool = DelegateParallelTool(
        provider=provider,
        tool_registry=create_default_registry(workspace_root=tmp_path),
        mesh_registry=create_default_mesh(),
        blackboard=bb,
    )
    out = asyncio.run(
        tool.invoke(
            {
                "tasks": [
                    {"specialist": "researcher", "task": "Task A", "label": "a"},
                    {"specialist": "math_analyst", "task": "Task B", "label": "b"},
                ]
            }
        )
    )
    assert "[a | specialist=researcher" in out
    assert "Ans A" in out
    assert "[b | specialist=math_analyst" in out
    assert "Ans B" in out
    assert "[shared_state]" in out


def test_mesh_run_and_stream_endpoints(monkeypatch: pytest.MonkeyPatch):
    class FakeMeshProvider(ScriptedMeshProvider):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(
                {
                    "Alpha": [
                        ProviderResponse(
                            message=ProviderMessage(role="assistant", content="Alpha done"),
                            model="fixture",
                        )
                    ],
                    "Beta": [
                        ProviderResponse(
                            message=ProviderMessage(role="assistant", content="Beta done"),
                            model="fixture",
                        )
                    ],
                }
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", FakeMeshProvider)
    client = TestClient(app)

    run_resp = client.post(
        "/api/agent/mesh/run",
        json={
            "tasks": [
                {"specialist": "researcher", "task": "Alpha", "label": "r1"},
                {"specialist": "math_analyst", "task": "Beta", "label": "m1"},
            ],
            "initial_state": {"topic": "M15"},
        },
    )
    assert run_resp.status_code == 200
    data = run_resp.json()
    assert len(data["outcomes"]) == 2
    assert data["shared_state"]["topic"] == "M15"

    with client.stream(
        "POST",
        "/api/agent/mesh/stream",
        json={
            "tasks": [
                {"specialist": "researcher", "task": "Alpha", "label": "r1"},
            ]
        },
    ) as stream_resp:
        assert stream_resp.status_code == 200
        body = "".join(stream_resp.iter_text())
    assert "event: subagent_event" in body
    assert "event: mesh_complete" in body
    assert "Alpha done" in body
