"""Specialist agent profiles and registry for Multi-Agent Mesh delegation."""
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class AgentProfile(BaseModel):
    """Defines a specialist subagent with isolated prompt and least-privilege tools."""

    name: str
    description: str
    system_prompt: str
    allowed_tools: List[str] = Field(default_factory=list)
    max_steps: int = Field(default=4, ge=1, le=10)


class AgentMeshRegistry:
    """Registry of specialist subagent profiles available for delegation."""

    def __init__(self) -> None:
        self._profiles: Dict[str, AgentProfile] = {}

    def register(self, profile: AgentProfile) -> None:
        """Register a specialist profile. Raises ValueError on duplicate names."""
        if not profile.name or not profile.name.strip():
            raise ValueError("AgentProfile name must not be empty")
        if profile.name in self._profiles:
            raise ValueError(f"Specialist '{profile.name}' is already registered")
        self._profiles[profile.name] = profile

    def get(self, name: str) -> Optional[AgentProfile]:
        """Return a specialist profile by name, or None if not found."""
        return self._profiles.get(name)

    def list_profiles(self) -> List[AgentProfile]:
        """Return all registered specialist profiles."""
        return list(self._profiles.values())


def create_default_mesh() -> AgentMeshRegistry:
    """Create a default mesh with focused, read-only specialist subagents."""
    mesh = AgentMeshRegistry()
    mesh.register(
        AgentProfile(
            name="researcher",
            description=(
                "Reads workspace files and checks current date/time to gather facts."
            ),
            system_prompt=(
                "You are a focused Research Specialist. "
                "Use list_dir, search_text, read_file, and get_current_time to gather accurate facts, "
                "then return a concise summary of what you found."
            ),
            allowed_tools=["list_dir", "search_text", "read_file", "get_current_time"],
            max_steps=4,
        )
    )
    mesh.register(
        AgentProfile(
            name="math_analyst",
            description=(
                "Performs accurate arithmetic calculations using the calculator tool."
            ),
            system_prompt=(
                "You are a Math Analyst Specialist. "
                "Always use the calculator tool for arithmetic and return the exact result."
            ),
            allowed_tools=["calculator"],
            max_steps=4,
        )
    )
    return mesh
