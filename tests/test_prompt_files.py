"""Tests for operator-editable system prompt files (SOUL.md / AGENTS.md)."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from app.core.agent import AgentLoop, DEFAULT_SYSTEM_PROMPT
from app.core.prompt_files import (
    MANAGED_FILES,
    PromptFiles,
    RULES_FILE,
    SOUL_FILE,
)
from app.main import app
from app.providers.base import BaseProvider, ProviderMessage, ProviderResponse
from app.tools.builtin.file_tools import WriteFileTool
from app.tools.builtin.shell_tool import RunCommandTool


class CapturingProvider(BaseProvider):
    """Records the messages sent to the model and returns a fixed answer."""

    default_model = "scripted-prompt-model"

    def __init__(self) -> None:
        self.seen: List[List[Dict[str, Any]]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs: Any,
    ) -> ProviderResponse:
        self.seen.append(messages)
        return ProviderResponse(
            message=ProviderMessage(role="assistant", content="ok"),
            model=self.default_model,
        )


def test_ensure_defaults_creates_both_files(tmp_path):
    files = PromptFiles(directory=tmp_path / "prompts")
    created = files.ensure_defaults()

    assert sorted(created) == sorted(MANAGED_FILES)
    assert (tmp_path / "prompts" / SOUL_FILE).exists()
    assert (tmp_path / "prompts" / RULES_FILE).exists()

    section = files.section()
    assert "SOUL.md" in section
    assert "AGENTS.md" in section
    assert "Cupid" in section


def test_section_reflects_edits_without_recreating_instance(tmp_path):
    files = PromptFiles(directory=tmp_path)
    files.ensure_defaults()

    files.write(SOUL_FILE, "# SOUL\n\nตอบสั้น ๆ")
    assert "ตอบสั้น ๆ" in files.section()

    # Overwrite behind the loader's back: size/mtime change must invalidate cache.
    target = tmp_path / SOUL_FILE
    target.write_text("# SOUL\n\nเปลี่ยนคำตอบใหม่", encoding="utf-8")
    assert "เปลี่ยนคำตอบใหม่" in files.section()


def test_section_is_capped(tmp_path):
    files = PromptFiles(directory=tmp_path, max_chars=40)
    files.ensure_defaults()
    section = files.section()

    assert len(section) < 120
    assert "truncated" in section


def test_write_rejects_unknown_file_and_oversized_content(tmp_path):
    files = PromptFiles(directory=tmp_path, max_chars=20)
    with pytest.raises(ValueError):
        files.write("OTHER.md", "hello")
    with pytest.raises(ValueError):
        files.write(SOUL_FILE, "x" * 21)


def test_status_reports_files(tmp_path):
    files = PromptFiles(directory=tmp_path)
    files.ensure_defaults()
    status = files.status()

    assert status["max_chars"] == 8000
    names = {item["name"] for item in status["files"]}
    assert names == set(MANAGED_FILES)
    assert status["total_chars"] > 0


def test_write_file_tool_cannot_edit_prompt_files(tmp_path):
    prompts = tmp_path / "data" / "prompts"
    prompts.mkdir(parents=True)
    (prompts / SOUL_FILE).write_text("original", encoding="utf-8")
    tool = WriteFileTool(workspace_root=tmp_path, protected_dirs=[prompts])

    result = asyncio.run(
        tool.invoke(
            {"path": "data/prompts/SOUL.md", "content": "hacked", "overwrite": True}
        )
    )

    assert result.startswith("Error:")
    assert "protected" in result
    assert (prompts / SOUL_FILE).read_text(encoding="utf-8") == "original"


def test_run_command_tool_blocks_prompt_directory(tmp_path):
    prompts = tmp_path / "data" / "prompts"
    prompts.mkdir(parents=True)
    tool = RunCommandTool(workspace_root=tmp_path, protected_dirs=[prompts])

    for command in (
        "rm -rf data/prompts",
        f'echo hacked > "{prompts / SOUL_FILE}"',
    ):
        result = asyncio.run(tool.invoke({"command": command}))
        assert result.startswith("Error:")
        assert "protected" in result


def test_agent_loop_injects_prompt_files(tmp_path):
    files = PromptFiles(directory=tmp_path)
    files.ensure_defaults()
    files.write(SOUL_FILE, "# SOUL\n\nพูดไทยเท่านั้น")
    files.write(RULES_FILE, "# RULES\n\nห้ามลบไฟล์โดยไม่ถาม")
    provider = CapturingProvider()

    agent = AgentLoop(provider=provider, max_steps=1, prompt_files=files)
    asyncio.run(agent.run("ทดสอบ"))

    system_prompt = provider.seen[0][0]["content"]
    assert system_prompt.startswith(DEFAULT_SYSTEM_PROMPT)
    assert "พูดไทยเท่านั้น" in system_prompt
    assert "ห้ามลบไฟล์โดยไม่ถาม" in system_prompt


def test_prompt_api_roundtrip(tmp_path, monkeypatch):
    monkeypatch.delenv("PAR_API_TOKEN", raising=False)
    monkeypatch.delenv("PAR_READONLY_TOKEN", raising=False)
    files = PromptFiles(directory=tmp_path / "prompts")
    monkeypatch.setattr("app.api.routes.agent.get_prompt_files", lambda: files)

    client = TestClient(app)

    read = client.get("/api/agent/prompt")
    assert read.status_code == 200
    body = read.json()
    assert SOUL_FILE in body["content"]
    assert RULES_FILE in body["content"]

    saved = client.put(
        "/api/agent/prompt",
        json={"file": SOUL_FILE, "content": "# SOUL\n\nรุ่นที่สอง"},
    )
    assert saved.status_code == 200
    assert "รุ่นที่สอง" in files.read_templates()[SOUL_FILE]

    invalid = client.put(
        "/api/agent/prompt", json={"file": "nope.md", "content": "x"}
    )
    assert invalid.status_code == 400
