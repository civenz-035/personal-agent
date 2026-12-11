"""Tests for M9: Run Lifecycle (Cancel, Timeout, RunManager, Streaming Resume)."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient

from app.core.agent import AgentLoop
from app.core.lifecycle import RunManager
from app.core.types import AgentEvent
from app.main import app
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)
from app.security import PendingApproval, SQLiteApprovalStore


class SlowProvider(BaseProvider):
    """Simulates a slow LLM call to test run_timeout_sec and cancellation."""

    default_model = "slow-m9-model"

    def __init__(self, delay_sec: float = 1.0):
        self.delay_sec = delay_sec

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        await asyncio.sleep(self.delay_sec)
        return ProviderResponse(
            message=ProviderMessage(role="assistant", content="Finished"),
            model="slow-m9-model",
        )


def test_agent_loop_run_timeout():
    events: List[AgentEvent] = []

    async def on_ev(ev: AgentEvent) -> None:
        events.append(ev)

    agent = AgentLoop(
        provider=SlowProvider(delay_sec=2.0),
        run_timeout_sec=0.05,
        on_event=on_ev,
    )
    result = asyncio.run(agent.run("Take too long"))

    assert result.stop_reason == "timeout"
    assert "timed out" in result.answer
    assert [e.event for e in events][-1] == "timeout"


def test_agent_loop_cancel_event_and_task_cancel():
    events: List[AgentEvent] = []

    async def on_ev(ev: AgentEvent) -> None:
        events.append(ev)

    async def run_and_cancel():
        cancel_event = asyncio.Event()
        agent = AgentLoop(
            provider=SlowProvider(delay_sec=2.0),
            cancel_event=cancel_event,
            on_event=on_ev,
        )
        mgr = RunManager()
        task = asyncio.create_task(agent.run("Will be cancelled"))
        mgr.register(run_id="r1", task=task, cancel_event=cancel_event)

        assert len(mgr.list_active()) == 1
        await asyncio.sleep(0.02)
        assert mgr.cancel("r1") is True
        res = await task
        mgr.unregister("r1")
        assert mgr.list_active() == []
        return res

    result = asyncio.run(run_and_cancel())
    assert result.stop_reason == "cancelled"
    assert "cancelled" in result.answer.lower()
    assert [e.event for e in events][-1] == "cancelled"


def test_fastapi_runs_and_cancel_endpoints():
    client = TestClient(app)

    resp_list = client.get("/api/agent/runs")
    assert resp_list.status_code == 200
    assert "runs" in resp_list.json()

    resp_404 = client.post("/api/agent/runs/missing-run-id/cancel")
    assert resp_404.status_code == 404


def test_fastapi_streaming_approval_resume(monkeypatch, tmp_path: Path):
    db_file = tmp_path / "approvals.db"
    store = SQLiteApprovalStore(db_path=db_file)
    store.save(
        PendingApproval(
            run_id="pause_stream_1",
            session_id=None,
            system_prompt="sys",
            model="mock-m9",
            max_steps=5,
            current_step=1,
            messages=[
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "Write a.txt"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "tc1",
                            "type": "function",
                            "function": {
                                "name": "calculator",
                                "arguments": '{"expression": "10 + 5"}',
                            },
                        }
                    ],
                },
            ],
            pending_tool_calls=[
                ToolCall(
                    id="tc1",
                    name="calculator",
                    arguments={"expression": "10 + 5"},
                )
            ],
            steps=[],
        )
    )

    class MockBedrock:
        default_model = "mock-m9"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def complete(self, messages, tools=None, model=None, **kwargs):
            return ProviderResponse(
                message=ProviderMessage(role="assistant", content="Resumed result: 15"),
                model="mock-m9",
            )

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", MockBedrock)
    monkeypatch.setattr(
        "app.api.routes.agent.SQLiteApprovalStore",
        lambda: SQLiteApprovalStore(db_path=db_file),
    )

    client = TestClient(app)
    with client.stream(
        "POST",
        "/api/agent/approvals/pause_stream_1/stream",
        json={"approved": True},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        body = "".join(resp.iter_text())

    assert "event: tool_result" in body
    assert "event: final_answer" in body
    assert "Resumed result: 15" in body
    assert store.get("pause_stream_1") is None
