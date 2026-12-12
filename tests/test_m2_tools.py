"""Tests for M2: BaseTool, ToolRegistry, Builtin Tools, and AgentLoop integration."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient
import pytest

from app.core.agent import AgentLoop
from app.main import app
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)
from app.tools import (
    CalculatorTool,
    GetCurrentTimeTool,
    ReadFileTool,
    ToolRegistry,
    create_default_registry,
)


class ScriptedToolProvider(BaseProvider):
    """Scripted provider for end-to-end AgentLoop + ToolRegistry tests."""

    default_model = "scripted-m2-model"

    def __init__(self, responses: List[ProviderResponse]):
        self._responses = list(responses)
        self.received_tools: List[Optional[List[Dict[str, Any]]]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        self.received_tools.append(tools)
        return self._responses.pop(0)


def test_registry_register_duplicate_and_schema():
    registry = ToolRegistry()
    calc = CalculatorTool()
    registry.register(calc)

    assert registry.list_tools() == ["calculator"]
    with pytest.raises(ValueError, match="already registered"):
        registry.register(calc)

    schemas = registry.to_openai_tools()
    assert len(schemas) == 1
    assert schemas[0]["type"] == "function"
    assert schemas[0]["function"]["name"] == "calculator"
    assert "expression" in schemas[0]["function"]["parameters"]["properties"]


def test_calculator_tool_safe_eval_and_security():
    tool = CalculatorTool()
    assert asyncio.run(tool.invoke({"expression": "(10 + 5) * 2"})) == "30"
    assert asyncio.run(tool.invoke({"expression": "7 / 2"})) == "3.5"

    div_zero = asyncio.run(tool.invoke({"expression": "10 / 0"}))
    assert "division by zero" in div_zero

    injection = asyncio.run(
        tool.invoke({"expression": "__import__('os').system('echo pwn')"})
    )
    assert injection.startswith("Error:")


def test_get_current_time_tool():
    tool = GetCurrentTimeTool()
    result = asyncio.run(tool.invoke({}))
    assert "UTC:" in result
    assert "Local:" in result


def test_read_file_tool_and_sandbox(tmp_path: Path):
    sample = tmp_path / "notes.txt"
    sample.write_text("line one\nline two\nline three\n", encoding="utf-8")

    tool = ReadFileTool(workspace_root=tmp_path)
    out = asyncio.run(tool.invoke({"path": "notes.txt", "start_line": 2, "end_line": 3}))
    assert "2: line two" in out
    assert "3: line three" in out
    assert "1: line one" not in out

    missing = asyncio.run(tool.invoke({"path": "missing.txt"}))
    assert "not found" in missing

    traversal = asyncio.run(tool.invoke({"path": "../secret.txt"}))
    assert "Access denied" in traversal


def test_registry_handles_unknown_tool_and_validation_errors():
    registry = create_default_registry()

    unknown = asyncio.run(
        registry.execute(ToolCall(id="1", name="nonexistent", arguments={}))
    )
    assert "unknown tool 'nonexistent'" in unknown

    bad_args = asyncio.run(
        registry.execute(ToolCall(id="2", name="calculator", arguments={"wrong": 123}))
    )
    assert "invalid arguments" in bad_args

    bad_json = asyncio.run(
        registry.execute(
            ToolCall(id="3", name="calculator", arguments={"_raw_invalid_json": "{oops"})
        )
    )
    assert "invalid JSON arguments" in bad_json


def test_registry_enforces_per_run_tool_allowlist():
    registry = create_default_registry()
    result = asyncio.run(
        registry.execute(
            ToolCall(id="hidden", name="run_command", arguments={"command": "whoami"}),
            allowed_names=["calculator"],
        )
    )
    assert "not enabled for this run" in result


def test_agent_loop_with_tool_registry_end_to_end():
    registry = create_default_registry()
    provider = ScriptedToolProvider(
        [
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ToolCall(
                            id="call_calc",
                            name="calculator",
                            arguments={"expression": "12 * 12"},
                        )
                    ],
                ),
                model="scripted-m2-model",
            ),
            ProviderResponse(
                message=ProviderMessage(
                    role="assistant",
                    content="12 * 12 equals 144.",
                ),
                model="scripted-m2-model",
            ),
        ]
    )

    agent = AgentLoop(
        provider=provider,
        tools=registry.to_openai_tools(),
        tool_executor=registry.execute,
        max_steps=5,
    )
    result = asyncio.run(agent.run("What is 12 * 12?"))

    assert result.stop_reason == "final_answer"
    assert result.total_steps == 2
    assert result.answer == "12 * 12 equals 144."
    assert result.steps[0].tool_results[0].output == "144"
    assert provider.received_tools[0] is not None
    assert len(provider.received_tools[0]) == len(registry.list_tools())
    assert len(provider.received_tools[0]) >= 10


def test_fastapi_list_agent_tools_endpoint():
    client = TestClient(app)
    resp = client.get("/api/agent/tools")
    assert resp.status_code == 200
    data = resp.json()
    core_tools = {
        "get_current_time",
        "calculator",
        "read_file",
        "write_file",
        "list_dir",
        "search_text",
        "run_command",
        "save_memory",
        "search_memory",
        "load_skill",
    }
    remote_tools = {"remote_nodes", "remote_ls", "remote_read", "remote_exec"}
    returned = set(data["tools"])
    assert core_tools.issubset(returned)
    assert (returned - core_tools).issubset(remote_tools)
    assert len(data["schemas"]) == len(data["tools"])
