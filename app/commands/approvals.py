"""Approval resolution helpers for chat-based slash commands (/approve, /reject)."""
from typing import Any, Dict, Optional
from uuid import uuid4

from app.core import AgentLoop
from app.core.prompt_files import PromptFiles
from app.memory import ContextManager, SQLiteMemoryStore, SQLiteSessionStore
from app.observability import RetryPolicy, SQLiteTraceStore
from app.providers.bedrock_mantle import BedrockMantleProvider
from app.security import PendingApproval, RiskLevel, SQLiteApprovalStore, SecurityPolicy
from app.skills import SkillRegistry
from app.tools import MCPClientManager, PluginLoader, create_default_registry


def _find_target_approval(
    store: SQLiteApprovalStore,
    session_id: str,
    run_id: Optional[str] = None,
) -> Optional[PendingApproval]:
    """Find a pending approval by run_id, or the latest one for session_id."""
    if run_id:
        pending = store.get(run_id.strip())
        if pending is not None and pending.session_id == session_id:
            return pending
        return None

    for item in store.list_pending():
        if item.get("session_id") == session_id:
            return store.get(item["run_id"])
    return None


async def resolve_chat_approval(
    session_id: str,
    approved: bool,
    run_id: Optional[str] = None,
    channel_name: str = "chat",
) -> Dict[str, Any]:
    """Approve or reject a pending tool call for a chat session and resume AgentLoop."""
    approval_store = SQLiteApprovalStore()
    pending = _find_target_approval(approval_store, session_id=session_id, run_id=run_id)
    if pending is None:
        detail = f"run_id '{run_id}'" if run_id else "this session"
        return {
            "reply": f"No pending approval found for {detail}.",
            "stop_reason": "command",
        }

    if not approved:
        approval_store.delete(pending.run_id)
        tool_names = ", ".join(tc.name for tc in pending.pending_tool_calls)
        return {
            "reply": f"Rejected `{pending.run_id}` ({tool_names}). Action cancelled.",
            "stop_reason": "command",
        }

    memory_store = SQLiteMemoryStore()
    skill_registry = SkillRegistry()
    registry = create_default_registry(
        memory_store=memory_store,
        session_id=session_id,
        skill_registry=skill_registry,
    )
    PluginLoader().load_into(registry)
    mcp_manager = MCPClientManager()
    await mcp_manager.connect_and_register(registry)

    def _risk_lookup(tool_name: str) -> RiskLevel:
        tool = registry.get(tool_name)
        return tool.risk_level if tool is not None else RiskLevel.READ_ONLY

    try:
        async with BedrockMantleProvider() as provider:
            agent = AgentLoop(
                provider=provider,
                system_prompt=pending.system_prompt,
                prompt_files=PromptFiles(),
                workspace_context=pending.workspace_context,
                memory_context=pending.memory_context,
                max_steps=pending.max_steps,
                tools=registry.to_openai_tools() or None,
                tool_executor=registry.execute,
                context_manager=ContextManager(),
                security_policy=SecurityPolicy(),
                tool_risk_lookup=_risk_lookup,
                retry_policy=RetryPolicy(),
                trace_store=SQLiteTraceStore(),
                session_id=session_id,
            )
            result = await agent.resume(
                messages=pending.messages,
                pending_tool_calls=pending.pending_tool_calls,
                steps=pending.steps,
                current_step=pending.current_step,
                approved=True,
                model=pending.model,
            )
    finally:
        await mcp_manager.close_all()

    approval_store.delete(pending.run_id)

    if result.stop_reason == "awaiting_approval":
        next_names = ", ".join(tc.name for tc in result.pending_tool_calls)
        next_id = f"{channel_name}_{uuid4().hex[:12]}"
        approval_store.save(
            PendingApproval(
                run_id=next_id,
                session_id=session_id,
                system_prompt=pending.system_prompt,
                workspace_context=pending.workspace_context,
                memory_context=pending.memory_context,
                model=result.model,
                max_steps=pending.max_steps,
                current_step=result.total_steps,
                history_offset=pending.history_offset,
                allowed_tools=pending.allowed_tools,
                messages=result.messages,
                pending_tool_calls=result.pending_tool_calls,
                steps=result.steps,
            )
        )
        return {
            "reply": (
                f"Next action requires approval ({next_names}).\n"
                f"Reply `/approve` or `/reject` (run_id: `{next_id}`)."
            ),
            "stop_reason": "awaiting_approval",
        }

    new_messages = result.messages[1 + pending.history_offset :]
    SQLiteSessionStore().append_messages(session_id, new_messages)
    return {
        "reply": result.answer or "(no response)",
        "stop_reason": result.stop_reason,
    }
