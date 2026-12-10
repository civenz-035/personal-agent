"""Tests for M4: SecurityPolicy, WriteFileTool, ApprovalStore, and HITL pause/resume."""
import asyncio
from pathlib import Path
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
from app.security import (
    PendingApproval,
    RiskLevel,
    SQLiteApprovalStore,
    SecurityPolicy,
)
from app.tools import WriteFileTool, create_default_registry


class ScriptedHITLProvider(BaseProvider):
    """Scripted provider for testing HITL pause and resume flows."""

    default_model = "scripted-m4-model"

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


def test_security_policy_decisions():
    policy = SecurityPolicy(blocked_tools={"calculator"})
    assert policy.evaluate("read_file", RiskLevel.READ_ONLY) == "allow"
    assert policy.evaluate("write_file", RiskLevel.WRITE) == "require_approval"
    assert policy.evaluate("shell", RiskLevel.DANGEROUS) == "require_approval"
    assert policy.evaluate("calculator", RiskLevel.READ_ONLY) == "deny"


def test_write_file_tool_and_sandbox(tmp_path: Path):
    tool = WriteFileTool(workspace_root=tmp_path)

    res1 = asyncio.run(
        tool.invoke({"path": "sub/hello.txt", "content": "hello world"})
    )
    assert "Successfully wrote" in res1
    assert (tmp_path / "sub" / "hello.txt").read_text(encoding="utf-8") == "hello world"

    # overwrite=False should refuse
    res2 = asyncio.run(
        tool.invoke({"path": "sub/hello.txt", "content": "new", "overwrite": False})
    )
    assert "already exists" in res2

    # overwrite=True should succeed
    res3 = asyncio.run(
        tool.invoke({"path": "sub/hello.txt", "content": "new", "overwrite": True})
    )
    assert "Successfully wrote" in res3
    assert (tmp_path / "sub" / "hello.txt").read_text(encoding="utf-8") == "new"

    # Path traversal blocked
    traversal = asyncio.run(
        tool.invoke({"path": "../escape.txt", "content": "bad"})
    )
    assert "Access denied" in traversal


def test_agent_loop_pauses_and_resumes_on_approval(tmp_path: Path):
    registry = create_default_registry(workspace_root=tmp_path)
    provider = ScriptedHITLProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="call_write",
                            name="write_file",
                            arguments={"path": "out.txt", "content": "approved data"},
                        )
                    ],
                ),
                model="scripted-m4-model",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content="File out.txt has been written.",
                ),
                model="scripted-m4-model",
            ),
        ]
    )

    agent = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        security_policy=SecurityPolicy(),
        tool_risk_lookup=lambda n: registry.get(n).risk_level,
        max_steps=5,
    )

    # 1. Run pauses before writing
    paused = asyncio.run(agent.run("Create out.txt"))
    assert paused.stop_reason == "awaiting_approval"
    assert len(paused.pending_tool_calls) == 1
    assert paused.pending_tool_calls[0].name == "write_file"
    assert not (tmp_path / "out.txt").exists()

    # 2. Resume with approved=True
    resumed = asyncio.run(
        agent.resume(
            messages=paused.messages,
            pending_tool_calls=paused.pending_tool_calls,
            steps=paused.steps,
            current_step=paused.total_steps,
            approved=True,
        )
    )
    assert resumed.stop_reason == "final_answer"
    assert resumed.answer == "File out.txt has been written."
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "approved data"


def test_agent_loop_resume_rejected_skips_execution(tmp_path: Path):
    registry = create_default_registry(workspace_root=tmp_path)
    provider = ScriptedHITLProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="call_write",
                            name="write_file",
                            arguments={"path": "blocked.txt", "content": "nope"},
                        )
                    ],
                ),
                model="scripted-m4-model",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content="Understood, I did not write blocked.txt.",
                ),
                model="scripted-m4-model",
            ),
        ]
    )

    agent = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        security_policy=SecurityPolicy(),
        tool_risk_lookup=lambda n: registry.get(n).risk_level,
        max_steps=5,
    )

    paused = asyncio.run(agent.run("Create blocked.txt"))
    assert paused.stop_reason == "awaiting_approval"

    resumed = asyncio.run(
        agent.resume(
            messages=paused.messages,
            pending_tool_calls=paused.pending_tool_calls,
            steps=paused.steps,
            current_step=paused.total_steps,
            approved=False,
            reason="Do not modify files right now",
        )
    )
    assert resumed.stop_reason == "final_answer"
    assert not (tmp_path / "blocked.txt").exists()
    assert "Do not modify files right now" in resumed.steps[0].tool_results[0].output


def test_sqlite_approval_store_round_trip(tmp_path: Path):
    store = SQLiteApprovalStore(db_path=tmp_path / "approvals.db")
    pending = PendingApproval(
        run_id="run_123",
        session_id="sess_1",
        system_prompt="sys",
        model="m4",
        max_steps=5,
        current_step=1,
        messages=[{"role": "user", "content": "hi"}],
        pending_tool_calls=[ToolCall(id="c1", name="write_file", arguments={"path": "a.txt", "content": "x"})],
    )
    store.save(pending)

    loaded = store.get("run_123")
    assert loaded is not None
    assert loaded.run_id == "run_123"
    assert loaded.pending_tool_calls[0].name == "write_file"

    items = store.list_pending()
    assert len(items) == 1
    assert items[0]["run_id"] == "run_123"

    assert store.delete("run_123") is True
    assert store.get("run_123") is None


def test_fastapi_approvals_endpoints():
    client = TestClient(app)
    resp = client.get("/api/agent/approvals")
    assert resp.status_code == 200
    assert "approvals" in resp.json()

    resp_404 = client.post(
        "/api/agent/approvals/nonexistent-run-id",
        json={"approved": True},
    )
    assert resp_404.status_code == 404
