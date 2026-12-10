"""DelegateTaskTool: spawns an isolated specialist AgentLoop for a subtask."""
from typing import Optional
from pydantic import BaseModel, Field

from app.core.agent import AgentLoop
from app.mesh.profiles import AgentMeshRegistry
from app.observability.retry import RetryPolicy
from app.observability.tracer import SQLiteTraceStore
from app.providers.base import BaseProvider
from app.security.policy import RiskLevel, SecurityPolicy
from app.tools.base import BaseTool
from app.tools.registry import ToolRegistry


class DelegateTaskArgs(BaseModel):
    specialist: str = Field(
        ...,
        description="Name of the specialist subagent to delegate to (e.g. 'researcher', 'math_analyst').",
    )
    task: str = Field(
        ...,
        description="Self-contained task description with all context the specialist needs.",
    )


class DelegateTaskTool(BaseTool):
    """Tool allowing a Coordinator Agent to delegate subtasks to isolated specialists."""

    name = "delegate_task"
    description = (
        "Delegate a focused subtask to a specialist subagent in an isolated context. "
        "Available specialists can be inspected via the mesh registry."
    )
    args_schema = DelegateTaskArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(
        self,
        provider: BaseProvider,
        tool_registry: ToolRegistry,
        mesh_registry: AgentMeshRegistry,
        current_depth: int = 0,
        max_depth: int = 1,
        trace_store: Optional[SQLiteTraceStore] = None,
    ) -> None:
        self.provider = provider
        self.tool_registry = tool_registry
        self.mesh_registry = mesh_registry
        self.current_depth = current_depth
        self.max_depth = max_depth
        self.trace_store = trace_store

    async def run(self, specialist: str, task: str) -> str:
        if self.current_depth >= self.max_depth:
            return (
                "Error: max delegation depth reached; "
                "complete the task directly without further delegation."
            )

        profile = self.mesh_registry.get(specialist)
        if profile is None:
            available = ", ".join(p.name for p in self.mesh_registry.list_profiles())
            return (
                f"Error: unknown specialist '{specialist}'. "
                f"Available specialists: {available or '(none)'}"
            )

        # Isolate tool access strictly to profile.allowed_tools (excluding delegate_task)
        sub_tool_schemas = self.tool_registry.to_openai_tools(
            allowed_names=profile.allowed_tools
        )

        def _risk_lookup(tool_name: str) -> RiskLevel:
            tool = self.tool_registry.get(tool_name)
            return tool.risk_level if tool is not None else RiskLevel.READ_ONLY

        sub_agent = AgentLoop(
            provider=self.provider,
            system_prompt=profile.system_prompt,
            max_steps=profile.max_steps,
            tools=sub_tool_schemas or None,
            tool_executor=lambda call: self.tool_registry.execute(
                call, allowed_names=profile.allowed_tools
            ),
            security_policy=SecurityPolicy(),
            tool_risk_lookup=_risk_lookup,
            retry_policy=RetryPolicy(),
            trace_store=self.trace_store,
        )

        result = await sub_agent.run(user_input=task)
        return (
            f"[specialist={profile.name} | steps={result.total_steps} | status={result.stop_reason}]\n"
            f"{result.answer}"
        )
