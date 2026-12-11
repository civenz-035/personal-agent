"""Channel Gateway abstractions and AgentLoop message bridge (Adapter Pattern)."""
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.channels.policies import ChannelPolicyStore
from app.core import AgentLoop, DEFAULT_SYSTEM_PROMPT
from app.core.prompt_files import PromptFiles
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
    is_group: bool = False
    group_id: Optional[str] = None
    is_mentioned: bool = False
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

    def is_configured(self) -> bool:
        """Whether this channel adapter has required configuration."""
        return False

    def status(self) -> Dict[str, Any]:
        """Return non-sensitive configuration status for this channel."""
        return {"configured": self.is_configured()}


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

        policy_store = ChannelPolicyStore()
        policy_store.ensure_defaults()
        decision = policy_store.evaluate(
            channel=inbound.channel,
            sender_id=inbound.sender_id,
            text=text,
            is_group=inbound.is_group,
            group_id=inbound.group_id,
            is_mentioned=inbound.is_mentioned,
        )
        if not decision.allowed:
            if decision.reply_text:
                await self.adapter.send_message(
                    OutboundMessage(
                        chat_id=inbound.chat_id,
                        text=decision.reply_text,
                        reply_to_message_id=inbound.message_id,
                    )
                )
            return {
                "session_id": session_id,
                "reply": decision.reply_text or "",
                "stop_reason": "policy_denied",
            }

        from app.commands import CommandRegistry

        cmd_registry = CommandRegistry()
        cmd_registry.ensure_defaults()
        parsed_cmd = CommandRegistry.parse(text)
        if parsed_cmd and parsed_cmd[0] in {"approve", "reject", "policy", "model", "reset"} and not decision.is_owner:
            reply_text = "Permission denied: only the owner can run this command."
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
                "stop_reason": "policy_denied",
            }

        session_model = session_store.get_session_model(session_id)
        cmd_result = await cmd_registry.dispatch(
            text=text,
            session_id=session_id,
            channel_name=self.adapter.channel_name,
            model=session_model,
        )
        if cmd_result is not None:
            if cmd_result.handled:
                reply_text = cmd_result.reply_text or ""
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
                    "stop_reason": cmd_result.stop_reason,
                }
            if cmd_result.expanded_prompt:
                text = cmd_result.expanded_prompt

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

        effective_system_prompt = self.system_prompt
        all_tools = registry.to_openai_tools() or []
        allowed_tool_names: Optional[List[str]] = None
        if decision.read_only_only:
            allowed_tool_names = [
                name
                for name in registry.list_tools()
                if _risk_lookup(name) == RiskLevel.READ_ONLY
            ]
            allowed_set = set(allowed_tool_names)
            all_tools = [
                t for t in all_tools if t.get("function", {}).get("name") in allowed_set
            ]
            effective_system_prompt = (
                f"{self.system_prompt}\n\n"
                "[Channel Policy] Current sender is a non-owner guest. "
                "Only read-only tools are enabled; do not reveal private files or secrets."
            )

        prompt_files = PromptFiles()

        try:
            async with BedrockMantleProvider() as provider:
                agent = AgentLoop(
                    provider=provider,
                    system_prompt=effective_system_prompt,
                    prompt_files=prompt_files,
                    memory_context=memory_context,
                    skills_context=skills_context,
                    max_steps=self.max_steps,
                    tools=all_tools or None,
                    tool_executor=lambda call: registry.execute(
                        call, allowed_names=allowed_tool_names
                    ),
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
                    model=session_model,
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
                f"Action requires approval ({pending_names}).\n"
                f"Reply `/approve` or `/reject` (run_id: `{approval_id}`), or review in the Web UI."
            )
        else:
            new_messages = result.messages[1 + agent.context_history_count :]
            session_store.append_messages(session_id, new_messages)
            reply_text = result.answer or "(no response)"

        delivery = await self.adapter.send_message(
            OutboundMessage(
                chat_id=inbound.chat_id,
                text=reply_text,
                reply_to_message_id=inbound.message_id,
            )
        )
        delivered = not (isinstance(delivery, dict) and delivery.get("error"))
        return {
            "session_id": session_id,
            "reply": reply_text,
            "stop_reason": result.stop_reason,
            "delivered": delivered,
        }

    async def handle_webhook(self, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Parse webhook payload and process every inbound message."""
        messages = self.adapter.parse_webhook(payload)
        outcomes: List[Dict[str, Any]] = []
        for msg in messages:
            outcomes.append(await self.handle_message(msg))
        return outcomes
