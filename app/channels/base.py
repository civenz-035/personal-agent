"""Channel Gateway abstractions and AgentLoop message bridge (Adapter Pattern)."""
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.core import AgentLoop, DEFAULT_SYSTEM_PROMPT
from app.memory import ContextManager, SQLiteMemoryStore, SQLiteSessionStore
from app.observability import RetryPolicy, SQLiteTraceStore
from app.providers.bedrock_mantle import BedrockMantleProvider
from app.security import PendingApproval, RiskLevel, SQLiteApprovalStore, SecurityPolicy
from app.skills import SkillRegistry
from app.tools import MCPClientManager, PluginLoader, create_default_registry


class InboundMessage(BaseModel):
    """Normalized incoming message from any chat platform."""

    channel: str
    sender_id: str
    chat_id: str
    text: str
    message_id: Optional[str] = None
    sender_name: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @property
    def session_id(self) -> str:
        return f"{self.channel}:{self.chat_id}"


class OutboundMessage(BaseModel):
    """Normalized outgoing message to send back through a ChannelAdapter."""

    chat_id: str
    text: str
    reply_to_message_id: Optional[str] = None


class ChannelAdapter(ABC):
    """Abstract adapter for external messaging channels (WhatsApp, Telegram, etc.)."""

    channel_name: str

    @abstractmethod
    def parse_webhook(self, payload: Dict[str, Any]) -> List[InboundMessage]:
        """Extract normalized InboundMessages from a channel webhook payload."""
        raise NotImplementedError

    @abstractmethod
    async def send_message(self, message: OutboundMessage) -> Dict[str, Any]:
        """Send an OutboundMessage back to the channel."""
        raise NotImplementedError


class ChannelGateway:
    """Routes InboundMessages through AgentLoop and sends replies via ChannelAdapter."""

    def __init__(
        self,
        adapter: ChannelAdapter,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        max_steps: int = 5,
    ) -> None:
        self.adapter = adapter
        self.system_prompt = system_prompt
        self.max_steps = max_steps

    async def handle_message(self, inbound: InboundMessage) -> Dict[str, Any]:
        """Process a single InboundMessage and deliver the reply via adapter."""
        text = (inbound.text or "").strip()
        session_store = SQLiteSessionStore()
        session_id = inbound.session_id

        if text.lower() in {"/clear", "/new", "/reset"}:
            session_store.clear_session(session_id)
            reply_text = "Session cleared. Starting a fresh conversation."
            await self.adapter.send_message(
                OutboundMessage(
                    chat_id=inbound.chat_id,
                    text=reply_text,
                    reply_to_message_id=inbound.message_id,
                )
            )
            return {"session_id": session_id, "reply": reply_text, "stop_reason": "command"}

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

        recalled = memory_store.search(text, limit=5) if text else []
        memory_context = SQLiteMemoryStore.format_for_context(recalled, max_chars=2000)
        skills_context = skill_registry.format_index_for_context(prompt=text)
        history = session_store.get_history(session_id)

        def _risk_lookup(tool_name: str) -> RiskLevel:
            tool = registry.get(tool_name)
            return tool.risk_level if tool is not None else RiskLevel.READ_ONLY

        try:
            async with BedrockMantleProvider() as provider:
                agent = AgentLoop(
                    provider=provider,
                    system_prompt=self.system_prompt,
                    memory_context=memory_context,
                    skills_context=skills_context,
                    max_steps=self.max_steps,
                    tools=registry.to_openai_tools() or None,
                    tool_executor=registry.execute,
                    context_manager=ContextManager(),
                    security_policy=SecurityPolicy(),
                    tool_risk_lookup=_risk_lookup,
                    retry_policy=RetryPolicy(),
                    trace_store=SQLiteTraceStore(),
                    session_id=session_id,
                )
                result = await agent.run(
                    user_input=text,
                    history=history or None,
                )
        finally:
            await mcp_manager.close_all()

        if result.stop_reason == "awaiting_approval":
            pending_names = ", ".join(tc.name for tc in result.pending_tool_calls)
            approval_id = f"{self.adapter.channel_name}_{uuid4().hex[:12]}"
            SQLiteApprovalStore().save(
                PendingApproval(
                    run_id=approval_id,
                    session_id=session_id,
                    system_prompt=self.system_prompt,
                    memory_context=memory_context,
                    model=result.model,
                    max_steps=self.max_steps,
                    current_step=result.total_steps,
                    history_offset=agent.context_history_count,
                    allowed_tools=registry.list_tools(),
                    messages=result.messages,
                    pending_tool_calls=result.pending_tool_calls,
                    steps=result.steps,
                )
            )
            reply_text = (
                f"Action requires approval ({pending_names}). "
                f"Review run_id '{approval_id}' in the Web UI."
            )
        else:
            new_messages = result.messages[1 + agent.context_history_count :]
            session_store.append_messages(session_id, new_messages)
            reply_text = result.answer or "(no response)"

        await self.adapter.send_message(
            OutboundMessage(
                chat_id=inbound.chat_id,
                text=reply_text,
                reply_to_message_id=inbound.message_id,
            )
        )
        return {
            "session_id": session_id,
            "reply": reply_text,
            "stop_reason": result.stop_reason,
        }

    async def handle_webhook(self, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Parse webhook payload and process every inbound message."""
        messages = self.adapter.parse_webhook(payload)
        outcomes: List[Dict[str, Any]] = []
        for msg in messages:
            outcomes.append(await self.handle_message(msg))
        return outcomes
