"""Layered prompt context, token budgets, and history summarization helpers."""
import json
from typing import Any, Dict, List, Optional


class ContextManager:
    """Builds bounded context while preserving recent turns and useful old details."""

    def __init__(
        self,
        max_history_tokens: int = 6000,
        max_tool_output_chars: int = 4000,
        system_budget_tokens: int = 2000,
        memory_budget_tokens: int = 1000,
        tools_budget_tokens: int = 2500,
        history_budget_tokens: Optional[int] = None,
        summarize_threshold_tokens: Optional[int] = None,
    ) -> None:
        self.max_history_tokens = max_history_tokens
        self.max_tool_output_chars = max_tool_output_chars
        self.system_budget_tokens = system_budget_tokens
        self.memory_budget_tokens = memory_budget_tokens
        self.tools_budget_tokens = tools_budget_tokens
        self.history_budget_tokens = history_budget_tokens or max_history_tokens
        self.summarize_threshold_tokens = summarize_threshold_tokens or max_history_tokens

    @staticmethod
    def estimate_message_tokens(message: Dict[str, Any]) -> int:
        serialized = json.dumps(message, ensure_ascii=False)
        return max(1, len(serialized) // 4 + 4)

    def estimate_tokens(self, messages: List[Dict[str, Any]]) -> int:
        return sum(self.estimate_message_tokens(m) for m in messages)

    def assemble_system_prompt(
        self,
        core_rules: str,
        workspace_context: str = "",
        memory: str = "",
        conversation_summary: str = "",
        skills_context: str = "",
    ) -> str:
        """Assemble system layers with independent caps for injected context."""
        sections = [core_rules.strip()]
        for label, value, budget in (
            ("Workspace context", workspace_context, self.system_budget_tokens),
            ("Available skills", skills_context, self.system_budget_tokens),
            ("Memory", memory, self.memory_budget_tokens),
            ("Earlier conversation", conversation_summary, self.memory_budget_tokens),
        ):
            if value and len(value) // 4 <= budget:
                sections.append("## " + label + "\n" + value.strip())
        return "\n\n".join(part for part in sections if part)

    def trim_history(
        self, history: List[Dict[str, Any]], max_tokens: int = 0
    ) -> List[Dict[str, Any]]:
        budget = max_tokens if max_tokens > 0 else self.history_budget_tokens
        kept_reversed: List[Dict[str, Any]] = []
        used_tokens = 0
        for msg in reversed(history):
            cost = self.estimate_message_tokens(msg)
            if kept_reversed and used_tokens + cost > budget:
                break
            kept_reversed.append(msg)
            used_tokens += cost
        trimmed = list(reversed(kept_reversed))
        # A conversation may contain a tool-call assistant message followed by
        # tool observations. Never start the retained window inside that group.
        while trimmed and (
            trimmed[0].get("role") == "tool"
            or (trimmed[0].get("role") == "assistant" and trimmed[0].get("tool_calls"))
        ):
            trimmed.pop(0)
        return trimmed

    async def summarize_history(self, provider: Any, history: List[Dict[str, Any]], model: Optional[str] = None) -> List[Dict[str, Any]]:
        """Replace old history with a compact summary when the threshold is crossed."""
        if self.estimate_tokens(history) <= self.summarize_threshold_tokens:
            return self.trim_history(history)
        recent = self.trim_history(history, max_tokens=max(1, self.history_budget_tokens // 2))
        # Use a prefix split, avoiding equality issues with repeated messages.
        old_count = max(0, len(history) - len(recent))
        old = history[:old_count]
        if not old:
            return self.trim_history(history)
        transcript = "\n".join(
            json.dumps(message, ensure_ascii=False, sort_keys=True) for message in old
        )
        try:
            response = await provider.complete(
                messages=[
                    {"role": "system", "content": "Summarize prior conversation as concise durable context. Preserve user goals, preferences, decisions, and unresolved questions. Do not invent facts."},
                    {"role": "user", "content": transcript[:24000]},
                ], tools=None, model=model, temperature=0.2, max_tokens=700,
            )
            summary = response.message.content or ""
        except Exception:
            # Provider failure should not prevent the user request from running.
            return self.trim_history(history)
        if not summary:
            return self.trim_history(history)
        return self.trim_history(
            [{"role": "system", "content": "Earlier conversation summary: " + summary}]
            + recent
        )

    def cap_tool_output(self, output: str) -> str:
        if len(output) <= self.max_tool_output_chars:
            return output
        omitted = len(output) - self.max_tool_output_chars
        return output[: self.max_tool_output_chars] + f"\n... [output truncated: {omitted} chars omitted]"
