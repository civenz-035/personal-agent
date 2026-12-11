"""Parallel fan-out workflow runner with shared state and subagent streaming (M15)."""
import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from app.core.agent import AgentLoop
from app.core.types import AgentEvent
from app.mesh.profiles import AgentMeshRegistry, AgentProfile
from app.mesh.state import MeshBlackboard, SharedStateTool
from app.observability.retry import RetryPolicy
from app.observability.tracer import SQLiteTraceStore
from app.providers.base import BaseProvider, ToolCall
from app.security.policy import RiskLevel, SecurityPolicy
from app.tools.registry import ToolRegistry

SubagentEventCallback = Callable[[str, AgentEvent], Awaitable[None]]


class SubagentTaskSpec(BaseModel):
    """Specification for a single specialist subtask in a parallel mesh run."""

    specialist: str = Field(..., min_length=1)
    task: str = Field(..., min_length=1)
    label: Optional[str] = None


class SubagentOutcome(BaseModel):
    """Structured result from a single subagent execution."""

    label: str
    specialist: str
    answer: str
    stop_reason: str
    total_steps: int = 0
    error: Optional[str] = None


class MeshWorkflowRunner:
    """Executes multiple specialist subagents concurrently with shared state & live events."""

    def __init__(
        self,
        provider: BaseProvider,
        tool_registry: ToolRegistry,
        mesh_registry: AgentMeshRegistry,
        blackboard: Optional[MeshBlackboard] = None,
        trace_store: Optional[SQLiteTraceStore] = None,
    ) -> None:
        self.provider = provider
        self.tool_registry = tool_registry
        self.mesh_registry = mesh_registry
        self.blackboard = blackboard
        self.trace_store = trace_store

    def _build_subagent_tools(
        self, profile: AgentProfile, state_tool: Optional[SharedStateTool]
    ) -> tuple:
        allowed = list(profile.allowed_tools)
        schemas = list(self.tool_registry.to_openai_tools(allowed_names=allowed))
        if state_tool is not None:
            schemas.append(state_tool.to_openai_schema())

        async def _execute(call: ToolCall) -> str:
            if state_tool is not None and call.name == state_tool.name:
                return await state_tool.invoke(call.arguments)
            return await self.tool_registry.execute(call, allowed_names=allowed)

        def _risk_lookup(tool_name: str) -> RiskLevel:
            if state_tool is not None and tool_name == state_tool.name:
                return state_tool.risk_level
            tool = self.tool_registry.get(tool_name)
            return tool.risk_level if tool is not None else RiskLevel.READ_ONLY

        return schemas, _execute, _risk_lookup

    async def run_one(
        self,
        spec: SubagentTaskSpec,
        index: int = 0,
        on_subagent_event: Optional[SubagentEventCallback] = None,
    ) -> SubagentOutcome:
        label = spec.label or f"{spec.specialist}-{index + 1}"
        profile = self.mesh_registry.get(spec.specialist)
        if profile is None:
            available = ", ".join(p.name for p in self.mesh_registry.list_profiles())
            return SubagentOutcome(
                label=label,
                specialist=spec.specialist,
                answer="",
                stop_reason="error",
                error=(
                    f"unknown specialist '{spec.specialist}'. "
                    f"Available specialists: {available or '(none)'}"
                ),
            )

        state_tool = (
            SharedStateTool(blackboard=self.blackboard, author=label)
            if self.blackboard is not None
            else None
        )
        schemas, executor, risk_lookup = self._build_subagent_tools(profile, state_tool)

        async def _forward_event(ev: AgentEvent) -> None:
            if on_subagent_event is not None:
                await on_subagent_event(label, ev)

        sub_agent = AgentLoop(
            provider=self.provider,
            system_prompt=profile.system_prompt,
            max_steps=profile.max_steps,
            tools=schemas or None,
            tool_executor=executor,
            security_policy=SecurityPolicy(),
            tool_risk_lookup=risk_lookup,
            retry_policy=RetryPolicy(),
            trace_store=self.trace_store,
            on_event=_forward_event if on_subagent_event is not None else None,
        )

        result = await sub_agent.run(user_input=spec.task)
        return SubagentOutcome(
            label=label,
            specialist=profile.name,
            answer=result.answer,
            stop_reason=result.stop_reason,
            total_steps=result.total_steps,
        )

    async def run_parallel(
        self,
        tasks: List[SubagentTaskSpec],
        concurrency: int = 4,
        on_subagent_event: Optional[SubagentEventCallback] = None,
    ) -> List[SubagentOutcome]:
        """Fan out subtasks concurrently, isolating per-subagent errors."""
        if not tasks:
            return []
        sem = asyncio.Semaphore(max(1, int(concurrency)))

        async def _guarded(idx: int, spec: SubagentTaskSpec) -> SubagentOutcome:
            async with sem:
                try:
                    return await self.run_one(
                        spec, index=idx, on_subagent_event=on_subagent_event
                    )
                except Exception as exc:
                    label = spec.label or f"{spec.specialist}-{idx + 1}"
                    return SubagentOutcome(
                        label=label,
                        specialist=spec.specialist,
                        answer="",
                        stop_reason="error",
                        error=str(exc),
                    )

        results = await asyncio.gather(
            *(_guarded(i, spec) for i, spec in enumerate(tasks))
        )
        return list(results)
