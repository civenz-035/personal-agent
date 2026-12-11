"""Agent routes - M1/M2/M3/M4 AgentLoop, Tools, Memory, and HITL Approval endpoints."""
import asyncio
from typing import Any, Dict, List, Optional
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.commands import CommandRegistry
from app.config import AppSettings
from app.core import AgentLoop, DEFAULT_SYSTEM_PROMPT, get_run_manager
from app.core.types import AgentEvent, AgentStep
from app.core.prompt_files import get_prompt_files
from app.memory import (
    ContextManager,
    MemoryType,
    SQLiteMemoryStore,
    SQLiteSessionStore,
)
from app.mesh import (
    DelegateParallelTool,
    DelegateTaskTool,
    MeshBlackboard,
    MeshWorkflowRunner,
    SharedStateTool,
    SubagentTaskSpec,
    create_default_mesh,
)
from app.observability import RetryPolicy, SQLiteTraceStore
from app.providers.base import ToolCall
from app.providers.bedrock_mantle import BedrockMantleProvider
from app.security import (
    PendingApproval,
    RiskLevel,
    Role,
    SQLiteApprovalStore,
    SecurityPolicy,
    require_auth,
)
from app.skills import SkillRegistry
from app.tools import (
    MCPClient,
    MCPClientManager,
    MCPConfigStore,
    MCPServerConfig,
    PluginLoader,
    ToolRegistry,
    create_default_registry,
)

router = APIRouter()


class AgentRunRequest(BaseModel):
    prompt: str
    session_id: Optional[str] = None
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    workspace_context: str = ""
    memory_context: str = ""
    model: Optional[str] = None
    max_steps: int = Field(default=5, ge=1, le=20)
    max_history_tokens: int = Field(default=6000, ge=256, le=100000)
    temperature: float = 0.7
    max_tokens: int = 4096
    enabled_tools: Optional[List[str]] = None
    enable_mesh: bool = False
    run_timeout_sec: Optional[float] = Field(default=None, ge=1.0, le=600.0)


class AgentRunResponse(BaseModel):
    answer: str
    stop_reason: str
    total_steps: int
    model: str
    session_id: Optional[str] = None
    run_id: Optional[str] = None
    trace_id: Optional[str] = None
    usage: Dict[str, int] = Field(default_factory=dict)
    pending_tool_calls: List[ToolCall] = Field(default_factory=list)
    steps: List[AgentStep]


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    reason: Optional[str] = None


class MeshRunRequest(BaseModel):
    tasks: List[SubagentTaskSpec] = Field(..., min_length=1)
    concurrency: int = Field(default=4, ge=1, le=8)
    initial_state: Dict[str, Any] = Field(default_factory=dict)


class MemoryCreateRequest(BaseModel):
    content: str = Field(..., min_length=1)
    memory_type: MemoryType = "fact"
    tags: Optional[List[str]] = None
    source_session_id: Optional[str] = None
    importance: int = Field(default=5, ge=1, le=10)


def _build_memory_context(
    prompt: str,
    explicit_memory: str,
    memory_store: SQLiteMemoryStore,
    limit: int = 5,
    max_chars: int = 2000,
) -> str:
    """Combine caller-supplied memory_context with FTS5 auto-recalled memories."""
    recalled = memory_store.search(prompt, limit=limit) if prompt.strip() else []
    recalled_text = SQLiteMemoryStore.format_for_context(recalled, max_chars=max_chars)
    parts = [part for part in (explicit_memory.strip(), recalled_text.strip()) if part]
    return "\n\n".join(parts)


def _build_risk_lookup(registry: ToolRegistry):
    def lookup(tool_name: str) -> RiskLevel:
        tool = registry.get(tool_name)
        return tool.risk_level if tool is not None else RiskLevel.READ_ONLY

    return lookup


def _resolve_allowed_tools(
    registry: ToolRegistry, requested: Optional[List[str]]
) -> List[str]:
    available = registry.list_tools()
    if requested is None:
        return available
    unknown = sorted(set(requested) - set(available))
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown enabled_tools: {', '.join(unknown)}",
        )
    return list(dict.fromkeys(requested))


def _prepare_tool_schemas(
    registry: ToolRegistry,
    request: AgentRunRequest,
    provider: BedrockMantleProvider,
    trace_store: SQLiteTraceStore,
    on_subagent_event: Optional[Any] = None,
) -> Optional[List[Dict[str, Any]]]:
    if request.enable_mesh:
        mesh_registry = create_default_mesh()
        blackboard = MeshBlackboard()
        registry.register(
            DelegateTaskTool(
                provider=provider,
                tool_registry=registry,
                mesh_registry=mesh_registry,
                trace_store=trace_store,
                blackboard=blackboard,
                on_subagent_event=on_subagent_event,
            )
        )
        registry.register(
            DelegateParallelTool(
                provider=provider,
                tool_registry=registry,
                mesh_registry=mesh_registry,
                trace_store=trace_store,
                blackboard=blackboard,
                on_subagent_event=on_subagent_event,
            )
        )
        registry.register(SharedStateTool(blackboard=blackboard, author="coordinator"))
    allowed = _resolve_allowed_tools(registry, request.enabled_tools)
    return registry.to_openai_tools(allowed_names=allowed) or None


async def _prepare_runtime_registry(
    memory_store: Optional[Any] = None,
    session_id: Optional[str] = None,
    skill_registry: Optional[SkillRegistry] = None,
) -> tuple:
    """Create a ToolRegistry with builtins, local plugins, and enabled MCP tools."""
    registry = create_default_registry(
        memory_store=memory_store,
        session_id=session_id,
        skill_registry=skill_registry,
    )
    PluginLoader().load_into(registry)
    mcp_manager = MCPClientManager()
    await mcp_manager.connect_and_register(registry)
    return registry, mcp_manager


@router.get("/auth/status")
async def auth_status() -> Dict[str, Any]:
    """Report whether API token authentication is enabled."""
    cfg = AppSettings.from_env()
    return {
        "auth_required": bool(cfg.api_auth_token or cfg.api_readonly_token),
    }


@router.get("/agent/tools", dependencies=[Depends(require_auth(Role.READER))])
async def list_agent_tools() -> Dict[str, Any]:
    """List available builtin, plugin, and MCP tools with OpenAI schemas."""
    registry, mcp_manager = await _prepare_runtime_registry()
    try:
        return {
            "tools": registry.list_tools(),
            "tool_info": registry.list_tool_info(),
            "schemas": registry.to_openai_tools(),
            "mcp_errors": mcp_manager.errors,
        }
    finally:
        await mcp_manager.close_all()


@router.get("/agent/models", dependencies=[Depends(require_auth(Role.READER))])
async def list_agent_models() -> Dict[str, Any]:
    """List available LLM models from the provider, with safe fallback."""
    async with BedrockMantleProvider(timeout=5.0) as provider:
        default_model = provider.default_model
        try:
            models = await provider.list_models()
            models.sort(key=lambda m: (m["id"] != default_model, m["id"]))
            return {
                "default_model": default_model,
                "source": "proxy",
                "models": models,
            }
        except Exception as exc:
            return {
                "default_model": default_model,
                "source": "fallback",
                "error": str(exc),
                "models": [
                    {
                        "id": default_model,
                        "owned_by": "system",
                        "status": "fallback",
                        "region": "default",
                    }
                ],
            }


class PromptFileUpdate(BaseModel):
    file: str = Field(..., description="SOUL.md or AGENTS.md")
    content: str = Field(..., description="Full markdown content for the file")


@router.get("/agent/prompt", dependencies=[Depends(require_auth(Role.READER))])
async def read_agent_prompt() -> Dict[str, Any]:
    """Return the operator-editable prompt files and their status."""
    files = get_prompt_files()
    files.ensure_defaults()
    return {
        **files.status(),
        "content": files.read_templates(),
    }


@router.put("/agent/prompt", dependencies=[Depends(require_auth(Role.ADMIN))])
async def update_agent_prompt(payload: PromptFileUpdate) -> Dict[str, Any]:
    """Save one prompt file so the next run picks it up without a restart."""
    files = get_prompt_files()
    try:
        saved = files.write(payload.file, payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": saved, **files.status()}


@router.get("/agent/mesh", dependencies=[Depends(require_auth(Role.READER))])
async def list_mesh_specialists() -> Dict[str, Any]:
    """List available specialist subagent profiles in the default mesh."""
    mesh = create_default_mesh()
    return {
        "specialists": [p.model_dump() for p in mesh.list_profiles()],
    }


@router.post("/agent/mesh/run", dependencies=[Depends(require_auth(Role.ADMIN))])
async def run_mesh_workflow(request: MeshRunRequest) -> Dict[str, Any]:
    """Execute multiple specialist subagents in parallel with shared blackboard state."""
    registry, mcp_manager = await _prepare_runtime_registry()
    trace_store = SQLiteTraceStore()
    blackboard = MeshBlackboard(initial_state=request.initial_state)
    try:
        async with BedrockMantleProvider() as provider:
            runner = MeshWorkflowRunner(
                provider=provider,
                tool_registry=registry,
                mesh_registry=create_default_mesh(),
                blackboard=blackboard,
                trace_store=trace_store,
            )
            outcomes = await runner.run_parallel(
                request.tasks, concurrency=request.concurrency
            )
        return {
            "outcomes": [o.model_dump() for o in outcomes],
            "shared_state": blackboard.snapshot(),
        }
    finally:
        await mcp_manager.close_all()


@router.post("/agent/mesh/stream", dependencies=[Depends(require_auth(Role.ADMIN))])
async def stream_mesh_workflow(request: MeshRunRequest):
    """Stream live subagent_event SSE frames from parallel mesh specialists."""
    registry, mcp_manager = await _prepare_runtime_registry()
    trace_store = SQLiteTraceStore()
    blackboard = MeshBlackboard(initial_state=request.initial_state)

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()

        async def _on_subagent(label: str, ev: AgentEvent) -> None:
            await queue.put(
                AgentEvent(
                    event="subagent_event",
                    step_number=ev.step_number,
                    data={
                        "subagent": label,
                        "inner_event": ev.event,
                        "data": ev.data,
                    },
                )
            )

        async def _runner() -> None:
            try:
                async with BedrockMantleProvider() as provider:
                    runner = MeshWorkflowRunner(
                        provider=provider,
                        tool_registry=registry,
                        mesh_registry=create_default_mesh(),
                        blackboard=blackboard,
                        trace_store=trace_store,
                    )
                    outcomes = await runner.run_parallel(
                        request.tasks,
                        concurrency=request.concurrency,
                        on_subagent_event=_on_subagent,
                    )
                await queue.put(
                    AgentEvent(
                        event="mesh_complete",
                        step_number=0,
                        data={
                            "outcomes": [o.model_dump() for o in outcomes],
                            "shared_state": blackboard.snapshot(),
                        },
                    )
                )
            except Exception as exc:
                await queue.put(
                    AgentEvent(event="error", step_number=0, data={"detail": str(exc)})
                )
            finally:
                await mcp_manager.close_all()
                await queue.put(None)

        task = asyncio.create_task(_runner())
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item.to_sse()
        await task

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/agent/sessions", dependencies=[Depends(require_auth(Role.READER))])
async def list_sessions() -> Dict[str, Any]:
    """List persisted conversation sessions."""
    store = SQLiteSessionStore()
    return {"sessions": store.list_sessions()}


@router.get("/agent/sessions/{session_id}", dependencies=[Depends(require_auth(Role.READER))])
async def get_session_history(session_id: str) -> Dict[str, Any]:
    """Retrieve message history for a specific session_id."""
    store = SQLiteSessionStore()
    return {
        "session_id": session_id,
        "messages": store.get_history(session_id),
    }


@router.delete("/agent/sessions/{session_id}", dependencies=[Depends(require_auth(Role.ADMIN))])
async def delete_session(session_id: str) -> Dict[str, Any]:
    """Delete a persisted session and its messages."""
    store = SQLiteSessionStore()
    deleted = store.clear_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return {"deleted": True, "session_id": session_id}


@router.get("/memory", dependencies=[Depends(require_auth(Role.READER))])
async def list_or_search_memories(
    q: Optional[str] = None,
    memory_type: Optional[MemoryType] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """List or FTS5-search persisted long-term memories."""
    store = SQLiteMemoryStore()
    if q and q.strip():
        items = store.search(query=q, limit=limit, memory_type=memory_type)
    else:
        items = store.list_memories(memory_type=memory_type, limit=limit)
    return {
        "memories": [item.model_dump() for item in items],
        "count": len(items),
    }


@router.post("/memory", dependencies=[Depends(require_auth(Role.ADMIN))])
async def create_memory(request: MemoryCreateRequest) -> Dict[str, Any]:
    """Store a new long-term memory item."""
    store = SQLiteMemoryStore()
    item = store.add(
        content=request.content,
        memory_type=request.memory_type,
        tags=request.tags,
        source_session_id=request.source_session_id,
        importance=request.importance,
    )
    return {"memory": item.model_dump()}


@router.delete("/memory/{memory_id}", dependencies=[Depends(require_auth(Role.ADMIN))])
async def delete_memory(memory_id: str) -> Dict[str, Any]:
    """Delete a persisted long-term memory item."""
    store = SQLiteMemoryStore()
    deleted = store.delete(memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Memory '{memory_id}' not found")
    return {"deleted": True, "id": memory_id}


@router.get("/skills", dependencies=[Depends(require_auth(Role.READER))])
async def list_skills() -> Dict[str, Any]:
    """List discovered skills (progressive disclosure metadata only)."""
    registry = SkillRegistry()
    skills = registry.list_skills()
    return {
        "skills": [s.model_dump() for s in skills],
        "count": len(skills),
    }


@router.get("/skills/{name}", dependencies=[Depends(require_auth(Role.READER))])
async def get_skill(name: str) -> Dict[str, Any]:
    """Retrieve the full SKILL.md document for a specific skill."""
    registry = SkillRegistry()
    skill = registry.get_skill(name)
    if skill is None:
        raise HTTPException(status_code=404, detail=f"Skill '{name}' not found")
    return {"skill": skill.model_dump()}


@router.get("/tools/plugins", dependencies=[Depends(require_auth(Role.READER))])
async def list_tool_plugins() -> Dict[str, Any]:
    """List discovered Python tool plugins and any load errors."""
    registry = create_default_registry()
    report = PluginLoader().load_into(registry)
    return report.model_dump()


@router.get("/mcp/servers", dependencies=[Depends(require_auth(Role.READER))])
async def list_mcp_servers() -> Dict[str, Any]:
    """List configured MCP servers."""
    servers = MCPConfigStore().list_servers()
    return {"servers": [s.model_dump() for s in servers], "count": len(servers)}


@router.post("/mcp/servers", dependencies=[Depends(require_auth(Role.ADMIN))])
async def upsert_mcp_server(config: MCPServerConfig) -> Dict[str, Any]:
    """Register or update an MCP server configuration."""
    saved = MCPConfigStore().upsert_server(config)
    return {"server": saved.model_dump()}


@router.delete("/mcp/servers/{name}", dependencies=[Depends(require_auth(Role.ADMIN))])
async def delete_mcp_server(name: str) -> Dict[str, Any]:
    """Remove an MCP server configuration by name."""
    deleted = MCPConfigStore().delete_server(name)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"MCP server '{name}' not found")
    return {"deleted": True, "name": name}


@router.post(
    "/mcp/servers/{name}/discover",
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def discover_mcp_server_tools(name: str) -> Dict[str, Any]:
    """Connect to a configured MCP server and list its exposed tools."""
    config = MCPConfigStore().get_server(name)
    if config is None:
        raise HTTPException(status_code=404, detail=f"MCP server '{name}' not found")
    try:
        async with MCPClient(config) as client:
            tools = await client.list_tools()
        return {
            "server": name,
            "tools": [t.model_dump() for t in tools],
            "count": len(tools),
        }
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to discover tools from MCP server '{name}': {exc}",
        ) from exc


@router.get("/agent/approvals", dependencies=[Depends(require_auth(Role.READER))])
async def list_pending_approvals() -> Dict[str, Any]:
    """List all paused agent runs awaiting human approval."""
    approval_store = SQLiteApprovalStore()
    return {"approvals": approval_store.list_pending()}


@router.get("/agent/runs", dependencies=[Depends(require_auth(Role.READER))])
async def list_active_runs() -> Dict[str, Any]:
    """List currently active (in-flight) agent runs."""
    return {"runs": get_run_manager().list_active()}


@router.post(
    "/agent/runs/{run_id}/cancel",
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def cancel_active_run(run_id: str) -> Dict[str, Any]:
    """Cancel an in-flight agent run by run_id."""
    cancelled = get_run_manager().cancel(run_id)
    if not cancelled:
        raise HTTPException(
            status_code=404, detail=f"Active run '{run_id}' not found"
        )
    return {"cancelled": True, "run_id": run_id}


@router.get("/agent/traces", dependencies=[Depends(require_auth(Role.READER))])
async def list_traces(limit: int = 20) -> Dict[str, Any]:
    """List recent agent run traces."""
    trace_store = SQLiteTraceStore()
    return {"traces": trace_store.list_recent(limit=limit)}


@router.get("/agent/traces/{trace_id}", dependencies=[Depends(require_auth(Role.READER))])
async def get_trace(trace_id: str) -> Dict[str, Any]:
    """Inspect a full step-by-step run trace by trace_id."""
    trace_store = SQLiteTraceStore()
    trace = trace_store.get(trace_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Trace '{trace_id}' not found")
    return trace.model_dump()


@router.post(
    "/agent/approvals/{run_id}",
    response_model=AgentRunResponse,
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def resolve_approval(run_id: str, decision: ApprovalDecisionRequest):
    """Approve or reject a paused agent run and resume execution."""
    approval_store = SQLiteApprovalStore()
    pending = approval_store.get(run_id)
    if pending is None:
        raise HTTPException(
            status_code=404, detail=f"Pending approval '{run_id}' not found"
        )

    registry = create_default_registry()
    context_mgr = ContextManager()
    trace_store = SQLiteTraceStore()

    try:
        async with BedrockMantleProvider() as provider:
            if pending.enable_mesh:
                registry.register(
                    DelegateTaskTool(
                        provider=provider,
                        tool_registry=registry,
                        mesh_registry=create_default_mesh(),
                        trace_store=trace_store,
                    )
                )
            allowed_tool_names = (
                pending.allowed_tools
                if pending.allowed_tools is not None
                else registry.list_tools()
            )
            tool_schemas = registry.to_openai_tools(allowed_names=allowed_tool_names)
            agent = AgentLoop(
                provider=provider,
                system_prompt=pending.system_prompt,
                workspace_context=pending.workspace_context,
                memory_context=pending.memory_context,
                max_steps=pending.max_steps,
                tools=tool_schemas or None,
                tool_executor=lambda call: registry.execute(
                    call, allowed_names=allowed_tool_names
                ),
                context_manager=context_mgr,
                security_policy=SecurityPolicy(),
                tool_risk_lookup=_build_risk_lookup(registry),
                retry_policy=RetryPolicy(),
                trace_store=trace_store,
                session_id=pending.session_id,
            )
            result = await agent.resume(
                messages=pending.messages,
                pending_tool_calls=pending.pending_tool_calls,
                steps=pending.steps,
                current_step=pending.current_step,
                approved=decision.approved,
                reason=decision.reason,
                model=pending.model,
            )

            if result.stop_reason == "awaiting_approval":
                approval_store.save(
                    PendingApproval(
                        run_id=run_id,
                        session_id=pending.session_id,
                        system_prompt=pending.system_prompt,
                        workspace_context=pending.workspace_context,
                        memory_context=pending.memory_context,
                        model=result.model,
                        max_steps=pending.max_steps,
                        current_step=result.total_steps,
                        history_offset=pending.history_offset,
                        allowed_tools=allowed_tool_names,
                        enable_mesh=pending.enable_mesh,
                        messages=result.messages,
                        pending_tool_calls=result.pending_tool_calls,
                        steps=result.steps,
                    )
                )
                return AgentRunResponse(
                    answer=result.answer,
                    stop_reason=result.stop_reason,
                    total_steps=result.total_steps,
                    model=result.model,
                    session_id=pending.session_id,
                    run_id=run_id,
                    trace_id=result.trace_id,
                    usage=result.usage,
                    pending_tool_calls=result.pending_tool_calls,
                    steps=result.steps,
                )

            approval_store.delete(run_id)
            if pending.session_id:
                session_store = SQLiteSessionStore()
                new_messages = result.messages[1 + pending.history_offset :]
                session_store.append_messages(pending.session_id, new_messages)

            return AgentRunResponse(
                answer=result.answer,
                stop_reason=result.stop_reason,
                total_steps=result.total_steps,
                model=result.model,
                session_id=pending.session_id,
                run_id=run_id,
                trace_id=result.trace_id,
                usage=result.usage,
                steps=result.steps,
            )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post(
    "/agent/approvals/{run_id}/stream",
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def resolve_approval_stream(run_id: str, decision: ApprovalDecisionRequest):
    """Approve or reject a paused agent run and stream live SSE events on resume."""
    approval_store = SQLiteApprovalStore()
    pending = approval_store.get(run_id)
    if pending is None:
        raise HTTPException(
            status_code=404, detail=f"Pending approval '{run_id}' not found"
        )

    registry = create_default_registry()
    context_mgr = ContextManager()
    trace_store = SQLiteTraceStore()

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()

        async def _on_event(ev: AgentEvent) -> None:
            await queue.put(ev)

        async with BedrockMantleProvider() as provider:
            if pending.enable_mesh:
                registry.register(
                    DelegateTaskTool(
                        provider=provider,
                        tool_registry=registry,
                        mesh_registry=create_default_mesh(),
                        trace_store=trace_store,
                    )
                )
            allowed_tool_names = (
                pending.allowed_tools
                if pending.allowed_tools is not None
                else registry.list_tools()
            )
            tool_schemas = (
                registry.to_openai_tools(allowed_names=allowed_tool_names) or None
            )
            agent = AgentLoop(
                provider=provider,
                system_prompt=pending.system_prompt,
                workspace_context=pending.workspace_context,
                memory_context=pending.memory_context,
                max_steps=pending.max_steps,
                tools=tool_schemas,
                tool_executor=lambda call: registry.execute(
                    call, allowed_names=pending.allowed_tools
                ),
                context_manager=context_mgr,
                security_policy=SecurityPolicy(),
                tool_risk_lookup=_build_risk_lookup(registry),
                retry_policy=RetryPolicy(),
                trace_store=trace_store,
                session_id=pending.session_id,
                on_event=_on_event,
                run_id=run_id,
            )

            async def _runner():
                try:
                    return await agent.resume(
                        messages=pending.messages,
                        pending_tool_calls=pending.pending_tool_calls,
                        steps=pending.steps,
                        current_step=pending.current_step,
                        approved=decision.approved,
                        reason=decision.reason,
                        model=pending.model,
                    )
                except Exception as exc:
                    await queue.put(
                        AgentEvent(
                            event="error", step_number=0, data={"detail": str(exc)}
                        )
                    )
                    return None
                finally:
                    await queue.put(None)

            task = asyncio.create_task(_runner())
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item.to_sse()

            result = await task
            if result is not None:
                if result.stop_reason == "awaiting_approval":
                    approval_store.save(
                        PendingApproval(
                            run_id=run_id,
                            session_id=pending.session_id,
                            system_prompt=pending.system_prompt,
                            workspace_context=pending.workspace_context,
                            memory_context=pending.memory_context,
                            model=result.model,
                            max_steps=pending.max_steps,
                            current_step=result.total_steps,
                            history_offset=pending.history_offset,
                            allowed_tools=pending.allowed_tools,
                            enable_mesh=pending.enable_mesh,
                            messages=result.messages,
                            pending_tool_calls=result.pending_tool_calls,
                            steps=result.steps,
                        )
                    )
                else:
                    approval_store.delete(run_id)
                    if pending.session_id:
                        new_messages = result.messages[1 + pending.history_offset :]
                        SQLiteSessionStore().append_messages(
                            pending.session_id, new_messages
                        )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/agent/run",
    response_model=AgentRunResponse,
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def run_agent(request: AgentRunRequest):
    """Run a bounded AgentLoop with tools, memory, and HITL security gate."""
    effective_prompt = request.prompt
    cmd_res = await CommandRegistry().dispatch(
        text=request.prompt,
        session_id=request.session_id or "web:default",
        channel_name="web",
        model=request.model,
    )
    if cmd_res is not None:
        if cmd_res.handled:
            return AgentRunResponse(
                answer=cmd_res.reply_text or "",
                stop_reason=cmd_res.stop_reason,
                total_steps=0,
                model=request.model or "command",
                session_id=request.session_id,
                steps=[],
            )
        if cmd_res.expanded_prompt:
            effective_prompt = cmd_res.expanded_prompt

    memory_store = SQLiteMemoryStore()
    skill_registry = SkillRegistry()
    registry, mcp_manager = await _prepare_runtime_registry(
        memory_store=memory_store,
        session_id=request.session_id,
        skill_registry=skill_registry,
    )
    context_mgr = ContextManager(max_history_tokens=request.max_history_tokens)
    session_store = SQLiteSessionStore() if request.session_id else None
    trace_store = SQLiteTraceStore()
    effective_memory_context = _build_memory_context(
        effective_prompt, request.memory_context, memory_store
    )
    skills_context = skill_registry.format_index_for_context(prompt=effective_prompt)

    trimmed_history: List[Dict[str, Any]] = []
    if session_store and request.session_id:
        trimmed_history = session_store.get_history(request.session_id)

    run_id = uuid4().hex
    cancel_event = asyncio.Event()
    run_manager = get_run_manager()

    try:
        async with BedrockMantleProvider() as provider:
            tool_schemas = _prepare_tool_schemas(
                registry, request, provider, trace_store
            )
            allowed_tool_names = _resolve_allowed_tools(
                registry, request.enabled_tools
            )
            agent = AgentLoop(
                provider=provider,
                system_prompt=request.system_prompt,
                workspace_context=request.workspace_context,
                memory_context=effective_memory_context,
                skills_context=skills_context,
                max_steps=request.max_steps,
                tools=tool_schemas,
                tool_executor=lambda call: registry.execute(
                    call, allowed_names=allowed_tool_names
                ),
                context_manager=context_mgr,
                security_policy=SecurityPolicy(),
                tool_risk_lookup=_build_risk_lookup(registry),
                retry_policy=RetryPolicy(),
                trace_store=trace_store,
                session_id=request.session_id,
                run_id=run_id,
                run_timeout_sec=request.run_timeout_sec,
                cancel_event=cancel_event,
            )
            effective_model = request.model or (
                session_store.get_session_model(request.session_id)
                if session_store and request.session_id
                else None
            )
            task = asyncio.create_task(
                agent.run(
                    user_input=effective_prompt,
                    history=trimmed_history or None,
                    model=effective_model,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                )
            )
            run_manager.register(
                run_id=run_id,
                task=task,
                cancel_event=cancel_event,
                session_id=request.session_id,
            )
            try:
                result = await task
            finally:
                run_manager.unregister(run_id)
                await mcp_manager.close_all()

            if result.stop_reason == "awaiting_approval":
                approval_store = SQLiteApprovalStore()
                approval_store.save(
                    PendingApproval(
                        run_id=run_id,
                        session_id=request.session_id,
                        system_prompt=request.system_prompt,
                        workspace_context=request.workspace_context,
                        memory_context=effective_memory_context,
                        model=result.model,
                        max_steps=request.max_steps,
                        current_step=result.total_steps,
                        history_offset=agent.context_history_count,
                        allowed_tools=allowed_tool_names,
                        enable_mesh=request.enable_mesh,
                        messages=result.messages,
                        pending_tool_calls=result.pending_tool_calls,
                        steps=result.steps,
                    )
                )
                return AgentRunResponse(
                    answer=result.answer,
                    stop_reason=result.stop_reason,
                    total_steps=result.total_steps,
                    model=result.model,
                    session_id=request.session_id,
                    run_id=run_id,
                    trace_id=result.trace_id,
                    usage=result.usage,
                    pending_tool_calls=result.pending_tool_calls,
                    steps=result.steps,
                )

            if session_store and request.session_id:
                new_messages = result.messages[1 + agent.context_history_count :]
                session_store.append_messages(request.session_id, new_messages)

            return AgentRunResponse(
                answer=result.answer,
                stop_reason=result.stop_reason,
                total_steps=result.total_steps,
                model=result.model,
                session_id=request.session_id,
                run_id=run_id,
                trace_id=result.trace_id,
                usage=result.usage,
                steps=result.steps,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post(
    "/agent/approvals/{run_id}/stream",
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def resolve_approval_stream(run_id: str, decision: ApprovalDecisionRequest):
    """Approve or reject a paused agent run and stream live SSE events on resume."""
    approval_store = SQLiteApprovalStore()
    pending = approval_store.get(run_id)
    if pending is None:
        raise HTTPException(
            status_code=404, detail=f"Pending approval '{run_id}' not found"
        )

    registry = create_default_registry()
    context_mgr = ContextManager()
    trace_store = SQLiteTraceStore()

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()

        async def _on_event(ev: AgentEvent) -> None:
            await queue.put(ev)

        async with BedrockMantleProvider() as provider:
            if pending.enable_mesh:
                registry.register(
                    DelegateTaskTool(
                        provider=provider,
                        tool_registry=registry,
                        mesh_registry=create_default_mesh(),
                        trace_store=trace_store,
                    )
                )
            allowed_tool_names = (
                pending.allowed_tools
                if pending.allowed_tools is not None
                else registry.list_tools()
            )
            tool_schemas = (
                registry.to_openai_tools(allowed_names=allowed_tool_names) or None
            )
            agent = AgentLoop(
                provider=provider,
                system_prompt=pending.system_prompt,
                workspace_context=pending.workspace_context,
                memory_context=pending.memory_context,
                max_steps=pending.max_steps,
                tools=tool_schemas,
                tool_executor=lambda call: registry.execute(
                    call, allowed_names=pending.allowed_tools
                ),
                context_manager=context_mgr,
                security_policy=SecurityPolicy(),
                tool_risk_lookup=_build_risk_lookup(registry),
                retry_policy=RetryPolicy(),
                trace_store=trace_store,
                session_id=pending.session_id,
                on_event=_on_event,
                run_id=run_id,
            )

            async def _runner():
                try:
                    return await agent.resume(
                        messages=pending.messages,
                        pending_tool_calls=pending.pending_tool_calls,
                        steps=pending.steps,
                        current_step=pending.current_step,
                        approved=decision.approved,
                        reason=decision.reason,
                        model=pending.model,
                    )
                except Exception as exc:
                    await queue.put(
                        AgentEvent(
                            event="error", step_number=0, data={"detail": str(exc)}
                        )
                    )
                    return None
                finally:
                    await queue.put(None)

            task = asyncio.create_task(_runner())
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item.to_sse()

            result = await task
            if result is not None:
                if result.stop_reason == "awaiting_approval":
                    approval_store.save(
                        PendingApproval(
                            run_id=run_id,
                            session_id=pending.session_id,
                            system_prompt=pending.system_prompt,
                            workspace_context=pending.workspace_context,
                            memory_context=pending.memory_context,
                            model=result.model,
                            max_steps=pending.max_steps,
                            current_step=result.total_steps,
                            history_offset=pending.history_offset,
                            allowed_tools=pending.allowed_tools,
                            enable_mesh=pending.enable_mesh,
                            messages=result.messages,
                            pending_tool_calls=result.pending_tool_calls,
                            steps=result.steps,
                        )
                    )
                else:
                    approval_store.delete(run_id)
                    if pending.session_id:
                        new_messages = result.messages[1 + pending.history_offset :]
                        SQLiteSessionStore().append_messages(
                            pending.session_id, new_messages
                        )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/agent/run/stream",
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def run_agent_stream(request: AgentRunRequest):
    """Stream live AgentLoop events (SSE) for real-time monitoring."""
    effective_prompt = request.prompt
    cmd_res = await CommandRegistry().dispatch(
        text=request.prompt,
        session_id=request.session_id or "web:default",
        channel_name="web",
        model=request.model,
    )
    if cmd_res is not None:
        if cmd_res.handled:
            async def _cmd_stream():
                yield AgentEvent(
                    event="final_answer",
                    step_number=0,
                    data={
                        "answer": cmd_res.reply_text or "",
                        "stop_reason": cmd_res.stop_reason,
                        "total_steps": 0,
                        "model": request.model or "command",
                        "usage": {},
                    },
                ).to_sse()

            return StreamingResponse(
                _cmd_stream(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        if cmd_res.expanded_prompt:
            effective_prompt = cmd_res.expanded_prompt

    memory_store = SQLiteMemoryStore()
    skill_registry = SkillRegistry()
    registry, mcp_manager = await _prepare_runtime_registry(
        memory_store=memory_store,
        session_id=request.session_id,
        skill_registry=skill_registry,
    )
    context_mgr = ContextManager(max_history_tokens=request.max_history_tokens)
    session_store = SQLiteSessionStore() if request.session_id else None
    trace_store = SQLiteTraceStore()
    effective_memory_context = _build_memory_context(
        effective_prompt, request.memory_context, memory_store
    )
    skills_context = skill_registry.format_index_for_context(prompt=effective_prompt)

    trimmed_history: List[Dict[str, Any]] = []
    if session_store and request.session_id:
        trimmed_history = session_store.get_history(request.session_id)

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()
        run_id = uuid4().hex
        cancel_event = asyncio.Event()
        run_manager = get_run_manager()

        async def _on_event(ev: AgentEvent) -> None:
            await queue.put(ev)

        async def _on_subagent_event(label: str, ev: AgentEvent) -> None:
            await queue.put(
                AgentEvent(
                    event="subagent_event",
                    step_number=ev.step_number,
                    data={
                        "subagent": label,
                        "inner_event": ev.event,
                        "data": ev.data,
                    },
                )
            )

        async with BedrockMantleProvider() as provider:
            stream_tool_schemas = _prepare_tool_schemas(
                registry,
                request,
                provider,
                trace_store,
                on_subagent_event=_on_subagent_event,
            )
            allowed_tool_names = _resolve_allowed_tools(
                registry, request.enabled_tools
            )
            agent = AgentLoop(
                provider=provider,
                system_prompt=request.system_prompt,
                workspace_context=request.workspace_context,
                memory_context=effective_memory_context,
                skills_context=skills_context,
                max_steps=request.max_steps,
                tools=stream_tool_schemas,
                tool_executor=lambda call: registry.execute(
                    call, allowed_names=allowed_tool_names
                ),
                context_manager=context_mgr,
                security_policy=SecurityPolicy(),
                tool_risk_lookup=_build_risk_lookup(registry),
                retry_policy=RetryPolicy(),
                trace_store=trace_store,
                session_id=request.session_id,
                on_event=_on_event,
                run_id=run_id,
                run_timeout_sec=request.run_timeout_sec,
                cancel_event=cancel_event,
            )

            effective_model = request.model or (
                session_store.get_session_model(request.session_id)
                if session_store and request.session_id
                else None
            )

            async def _runner():
                try:
                    return await agent.run(
                        user_input=effective_prompt,
                        history=trimmed_history or None,
                        model=effective_model,
                        temperature=request.temperature,
                        max_tokens=request.max_tokens,
                    )
                except Exception as exc:
                    await queue.put(
                        AgentEvent(
                            event="error", step_number=0, data={"detail": str(exc)}
                        )
                    )
                    return None
                finally:
                    run_manager.unregister(run_id)
                    await mcp_manager.close_all()
                    await queue.put(None)

            task = asyncio.create_task(_runner())
            run_manager.register(
                run_id=run_id,
                task=task,
                cancel_event=cancel_event,
                session_id=request.session_id,
            )
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item.to_sse()

            result = await task
            if result is not None:
                if result.stop_reason == "awaiting_approval":
                    SQLiteApprovalStore().save(
                        PendingApproval(
                            run_id=run_id,
                            session_id=request.session_id,
                            system_prompt=request.system_prompt,
                            workspace_context=request.workspace_context,
                            memory_context=effective_memory_context,
                            model=result.model,
                            max_steps=request.max_steps,
                            current_step=result.total_steps,
                            history_offset=agent.context_history_count,
                            allowed_tools=allowed_tool_names,
                            enable_mesh=request.enable_mesh,
                            messages=result.messages,
                            pending_tool_calls=result.pending_tool_calls,
                            steps=result.steps,
                        )
                    )
                elif session_store and request.session_id:
                    new_messages = result.messages[1 + agent.context_history_count :]
                    session_store.append_messages(request.session_id, new_messages)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
