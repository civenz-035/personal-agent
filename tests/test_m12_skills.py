"""Tests for M12: Skills System (SKILL.md discovery, progressive disclosure, load_skill, API)."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import pytest

from app.config import get_settings
from app.main import app
from app.providers.base import BaseProvider, ProviderMessage, ProviderResponse, ToolCall
from app.skills import SkillRegistry, parse_skill_file
from app.tools.builtin import LoadSkillTool, create_default_registry


class ScriptedSkillProvider(BaseProvider):
    """Deterministic provider recording system prompts & tool observations."""

    def __init__(self, responses: List[ProviderResponse]) -> None:
        self._responses = list(responses)
        self.calls: List[List[Dict[str, Any]]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> ProviderResponse:
        self.calls.append([dict(m) for m in messages])
        return self._responses.pop(0)


def _write_skill(base_dir: Path, folder: str, content: str) -> Path:
    skill_dir = base_dir / folder
    skill_dir.mkdir(parents=True, exist_ok=True)
    path = skill_dir / "SKILL.md"
    path.write_text(content, encoding="utf-8")
    return path


def test_skill_discovery_and_progressive_disclosure(tmp_path: Path):
    _write_skill(
        tmp_path,
        "alpha-review",
        """---
name: alpha-review
description: Audit Python diffs for bugs and security issues.
triggers:
  - review
  - audit
---

SECRET_FULL_BODY_MARKER_ALPHA
1. Always inspect diffs carefully.
""",
    )
    _write_skill(
        tmp_path,
        "beta-deploy",
        """---
name: beta-deploy
description: Deploy FastAPI services safely.
triggers: [deploy, systemd]
---

SECRET_FULL_BODY_MARKER_BETA
1. Run pytest before restarting.
""",
    )

    registry = SkillRegistry(skills_dir=tmp_path)
    skills = registry.list_skills()
    assert [s.name for s in skills] == ["alpha-review", "beta-deploy"]
    assert skills[0].triggers == ["review", "audit"]

    matched = registry.match_skills("Please review this diff")
    assert [m.name for m in matched] == ["alpha-review"]

    # Progressive disclosure: index contains name & description, NOT full body!
    index_text = registry.format_index_for_context(prompt="Please review this diff")
    assert "alpha-review [matched]" in index_text
    assert "Audit Python diffs for bugs and security issues." in index_text
    assert "SECRET_FULL_BODY_MARKER_ALPHA" not in index_text
    assert "SECRET_FULL_BODY_MARKER_BETA" not in index_text

    # Full document only loaded when requested
    doc = registry.get_skill("alpha-review")
    assert doc is not None
    assert "SECRET_FULL_BODY_MARKER_ALPHA" in doc.body


def test_parse_skill_without_frontmatter(tmp_path: Path):
    path = _write_skill(tmp_path, "plain-skill", "# Plain Heading\nDo the thing.")
    doc = parse_skill_file(path)
    assert doc.name == "plain-skill"
    assert doc.description == "Plain Heading"
    assert "Do the thing." in doc.body


def test_load_skill_tool(tmp_path: Path):
    _write_skill(
        tmp_path,
        "civil-calc",
        """---
name: civil-calc
description: SI unit structural checks.
triggers: [beam]
---

Use kN and MPa consistently.
""",
    )
    registry = SkillRegistry(skills_dir=tmp_path)
    tool = LoadSkillTool(skill_registry=registry)

    ok_out = asyncio.run(tool.invoke({"name": "civil-calc"}))
    assert "# Skill: civil-calc" in ok_out
    assert "Use kN and MPa consistently." in ok_out

    err_out = asyncio.run(tool.invoke({"name": "missing-skill"}))
    assert "not found" in err_out
    assert "civil-calc" in err_out

    tool_registry = create_default_registry(workspace_root=tmp_path, skill_registry=registry)
    assert "load_skill" in tool_registry.list_tools()


def test_agent_run_loads_skill_on_demand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _write_skill(
        tmp_path,
        "concrete-mix",
        """---
name: concrete-mix
description: Concrete mix design guidelines.
triggers: [concrete, slump]
---

DETAILED_MIX_RULE: Use water-cement ratio <= 0.45 for exposure class XS1.
""",
    )
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    monkeypatch.setenv("SESSIONS_DB_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.setenv("TRACES_DB_PATH", str(tmp_path / "traces.db"))
    monkeypatch.setenv("APPROVALS_DB_PATH", str(tmp_path / "approvals.db"))
    get_settings.cache_clear()

    recorded_calls: List[List[Dict[str, Any]]] = []

    class FakeProvider(ScriptedSkillProvider):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(
                [
                    ProviderResponse(
                        message=ProviderMessage(
                            role="assistant",
                            content=None,
                            tool_calls=[
                                ToolCall(
                                    id="tc_skill_1",
                                    name="load_skill",
                                    arguments={"name": "concrete-mix"},
                                )
                            ],
                        ),
                        model="fixture",
                    ),
                    ProviderResponse(
                        message=ProviderMessage(
                            role="assistant",
                            content="Keep water-cement ratio <= 0.45.",
                        ),
                        model="fixture",
                    ),
                ]
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            recorded_calls.extend(self.calls)

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", FakeProvider)
    client = TestClient(app)

    resp = client.post(
        "/api/agent/run",
        json={"prompt": "Check concrete mix for marine exposure."},
    )
    assert resp.status_code == 200
    assert resp.json()["answer"] == "Keep water-cement ratio <= 0.45."

    # Step 1 system prompt has only metadata index, not full body
    step1_system = recorded_calls[0][0]["content"]
    assert "## Available skills" in step1_system
    assert "concrete-mix [matched]" in step1_system
    assert "DETAILED_MIX_RULE" not in step1_system

    # Step 2 tool observation contains the full loaded skill instructions
    step2_tool_obs = recorded_calls[1][-1]
    assert step2_tool_obs["role"] == "tool"
    assert "DETAILED_MIX_RULE" in step2_tool_obs["content"]
    get_settings.cache_clear()


def test_skills_http_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _write_skill(
        tmp_path,
        "sample-skill",
        """---
name: sample-skill
description: Sample skill description.
triggers: [sample]
---

Full sample body instructions.
""",
    )
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    get_settings.cache_clear()
    client = TestClient(app)

    list_resp = client.get("/api/skills")
    assert list_resp.status_code == 200
    data = list_resp.json()
    assert data["count"] == 1
    assert data["skills"][0]["name"] == "sample-skill"
    assert "body" not in data["skills"][0]

    detail_resp = client.get("/api/skills/sample-skill")
    assert detail_resp.status_code == 200
    assert "Full sample body instructions." in detail_resp.json()["skill"]["body"]

    missing_resp = client.get("/api/skills/does-not-exist")
    assert missing_resp.status_code == 404
    get_settings.cache_clear()
