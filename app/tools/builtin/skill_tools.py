"""Builtin tool for progressive-disclosure loading of SKILL.md instructions."""
from typing import Optional

from pydantic import BaseModel, Field

from app.security.policy import RiskLevel
from app.skills.loader import SkillRegistry
from app.tools.base import BaseTool


class LoadSkillArgs(BaseModel):
    """Arguments for loading a specialized skill by name."""

    name: str = Field(..., min_length=1, description="Exact name of the skill to load.")


class LoadSkillTool(BaseTool):
    """Load the full instructions for a specialized skill on demand."""

    name = "load_skill"
    description = (
        "Load the full instructions of a specialized skill by name when the "
        "current task matches that skill's description."
    )
    args_schema = LoadSkillArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, skill_registry: Optional[SkillRegistry] = None) -> None:
        self._skill_registry = skill_registry or SkillRegistry()

    async def run(self, name: str) -> str:
        skill = self._skill_registry.get_skill(name)
        if skill is None:
            available = [s.name for s in self._skill_registry.list_skills()]
            hint = ", ".join(available) if available else "none"
            return f"Error: skill '{name}' not found. Available skills: {hint}"
        return f"# Skill: {skill.name}\n{skill.description}\n\n{skill.body}"
