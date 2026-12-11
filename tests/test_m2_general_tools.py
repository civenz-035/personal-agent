"""Tests for general-purpose tools: list_dir, search_text, and run_command."""
import asyncio
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.agent import AgentLoop
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)
from app.security import RiskLevel, SecurityPolicy
from app.tools import (
    ListDirTool,
    RunCommandTool,
    SearchTextTool,
    create_default_registry,
)


def test_list_dir_tool_and_sandbox(tmp_path: Path):
    (tmp_path / "app").mkdir()
    (tmp_path / "README.md").write_text("hi", encoding="utf-8")
    (tmp_path / ".git").mkdir()

    tool = ListDirTool(workspace_root=tmp_path)
    out = asyncio.run(tool.invoke({"path": "."}))
    assert "app/" in out
    assert "README.md (2 bytes)" in out
    assert ".git" not in out

    traversal = asyncio.run(tool.invoke({"path": "../"}))
    assert "Access denied" in traversal


def test_search_text_tool(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "lib.py").write_text("def hello(): pass\n", encoding="utf-8")

    tool = SearchTextTool(workspace_root=tmp_path)
    out = asyncio.run(tool.invoke({"pattern": "def hello"}))
    assert "src/main.py:1: def hello():" in out
    assert ".venv" not in out

    no_match = asyncio.run(tool.invoke({"pattern": "nonexistent_symbol_xyz"}))
    assert "No matches found" in no_match


def test_run_command_tool_execution_timeout_and_sandbox(tmp_path: Path):
    tool = RunCommandTool(workspace_root=tmp_path)
    assert tool.risk_level == RiskLevel.DANGEROUS

    ok = asyncio.run(tool.invoke({"command": f'"{sys.executable}" -c "print(2 + 3)"'}))
    assert "exit_code: 0" in ok
    assert "5" in ok

    fail = asyncio.run(
        tool.invoke({"command": f'"{sys.executable}" -c "import sys; sys.exit(2)"'})
    )
    assert "exit_code: 2" in fail

    timed_out = asyncio.run(
        tool.invoke(
            {
                "command": f'"{sys.executable}" -c "import time; time.sleep(3)"',
                "timeout_sec": 1,
            }
        )
    )
    assert "timed out" in timed_out

    traversal = asyncio.run(tool.invoke({"command": "echo hi", "cwd": "../"}))
    assert "Access denied" in traversal


def test_agent_loop_pauses_on_run_command_then_executes_on_approval(tmp_path: Path):
    registry = create_default_registry(workspace_root=tmp_path)

    class ShellProvider(BaseProvider):
        default_model = "scripted-shell"

        def __init__(self, responses: List[ProviderResponse]):
            self._responses = list(responses)

        async def complete(
            self,
            messages: List[Dict[str, Any]],
            tools: Optional[List[Dict[str, Any]]] = None,
            model: Optional[str] = None,
            **kwargs,
        ) -> ProviderResponse:
            return self._responses.pop(0)

    provider = ShellProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="sh_1",
                            name="run_command",
                            arguments={
                                "command": f'"{sys.executable}" -c "print(\'hello-shell\')"'
                            },
                        )
                    ],
                ),
                model="scripted-shell",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant", content="Command printed hello-shell."
                ),
                model="scripted-shell",
            ),
        ]
    )

    agent = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        security_policy=SecurityPolicy(),
        tool_risk_lookup=lambda n: registry.get(n).risk_level,
    )

    paused = asyncio.run(agent.run("Run python print"))
    assert paused.stop_reason == "awaiting_approval"
    assert paused.pending_tool_calls[0].name == "run_command"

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
    assert "hello-shell" in resumed.steps[0].tool_results[0].output
