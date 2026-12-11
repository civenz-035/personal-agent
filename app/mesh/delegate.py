"""Delegation tools: single and parallel specialist AgentLoop spawning (M6 + M15)."""
import json
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.mesh.profiles import AgentMeshRegistry
from app.mesh.state import MeshBlackboard
from app.mesh.workflow import (
    MeshWorkflowRunner,
    SubagentEventCallback,
    SubagentTaskSpec,
)
from app.observability.tracer import SQLiteTraceStore
from app.providers.base import BaseProvider
from app.security.policy import RiskLevel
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


class DelegateParallelArgs(BaseModel):
    tasks: List[SubagentTaskSpec] = Field(
        ...,
        min_length=1,
        description="List of specialist subtasks to execute concurrently.",
    )
    concurrency: int = Field(
        default=4,
        ge=1,
        le=8,
        description="Maximum number of subagents to run simultaneously.",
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
        blackboard: Optional[MeshBlackboard] = None,
        on_subagent_event: Optional[SubagentEventCallback] = None,
    ) -> None:
        self.provider = provider
        self.tool_registry = tool_registry
        self.mesh_registry = mesh_registry
        self.current_depth = current_depth
        self.max_depth = max_depth
        self.trace_store = trace_store
        self.blackboard = blackboard
        self.on_subagent_event = on_subagent_event

    async def run(self, specialist: str, task: str) -> str:
        if self.current_depth >= self.max_depth:
            return (
                "Error: max delegation depth reached; "
                "complete the task directly without further delegation."
            )

        runner = MeshWorkflowRunner(
            provider=self.provider,
            tool_registry=self.tool_registry,
            mesh_registry=self.mesh_registry,
            blackboard=self.blackboard,
            trace_store=self.trace_store,
        )
        outcome = await runner.run_one(
            SubagentTaskSpec(specialist=specialist, task=task, label=specialist),
            on_subagent_event=self.on_subagent_event,
        )
        if outcome.error:
            return f"Error: {outcome.error}"
        return (
            f"[specialist={outcome.specialist} | steps={outcome.total_steps} | status={outcome.stop_reason}]\n"
            f"{outcome.answer}"
        )


class DelegateParallelTool(BaseTool):
    """Fan out multiple specialist subtasks in parallel with shared blackboard state."""

    name = "delegate_parallel"
    description = (
        "Run multiple specialist subagent tasks concurrently in parallel and "
        "return all outcomes along with shared mesh state."
    )
    args_schema = DelegateParallelArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(
        self,
        provider: BaseProvider,
        tool_registry: ToolRegistry,
        mesh_registry: AgentMeshRegistry,
        current_depth: int = 0,
        max_depth: int = 1,
        trace_store: Optional[SQLiteTraceStore] = None,
        blackboard: Optional[MeshBlackboard] = None,
        on_subagent_event: Optional[SubagentEventCallback] = None,
    ) -> None:
        self.provider = provider
        self.tool_registry = tool_registry
        self.mesh_registry = mesh_registry
        self.current_depth = current_depth
        self.max_depth = max_depth
        self.trace_store = trace_store
        self.blackboard = blackboard
        self.on_subagent_event = on_subagent_event

    async def run(self, tasks: List[Dict], concurrency: int = 4) -> str:
        if self.current_depth >= self.max_depth:
            return (
                "Error: max delegation depth reached; "
                "complete the task directly without further delegation."
            )

        specs = [
            t if isinstance(t, SubagentTaskSpec) else SubagentTaskSpec(**t)
            for t in tasks
        ]
        runner = MeshWorkflowRunner(
            provider=self.provider,
            tool_registry=self.tool_registry,
            mesh_registry=self.mesh_registry,
            blackboard=self.blackboard,
            trace_store=self.trace_store,
        )
        outcomes = await runner.run_parallel(
            specs,
            concurrency=concurrency,
            on_subagent_event=self.on_subagent_event,
        )
        lines: List[str] = []
        for o in outcomes:
            if o.error:
                lines.append(f"[{o.label} | specialist={o.specialist} | status=error] {o.error}")
            else:
                lines.append(
                    f"[{o.label} | specialist={o.specialist} | steps={o.total_steps} | status={o.stop_reason}]\n{o.answer}"
                )
        snap = self.blackboard.snapshot()
        if snap:
            lines.append(f"[shared_state] {json.dumps(snap, ensure_ascii=False)}")
        return "\n\n".join(lines)
