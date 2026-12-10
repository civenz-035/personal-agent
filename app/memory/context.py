"""Context window management: token estimation, safe history trimming, output capping."""
import json
from typing import Any, Dict, List


class ContextManager:
    """Keeps conversation history and tool outputs within safe token budgets."""

    def __init__(
        self,
        max_history_tokens: int = 6000,
        max_tool_output_chars: int = 4000,
    ) -> None:
        self.max_history_tokens = max_history_tokens
        self.max_tool_output_chars = max_tool_output_chars

    @staticmethod
    def estimate_message_tokens(message: Dict[str, Any]) -> int:
        """Estimate token count for a single message (~4 chars per token + overhead)."""
        serialized = json.dumps(message, ensure_ascii=False)
        return max(1, len(serialized) // 4 + 4)

    def estimate_tokens(self, messages: List[Dict[str, Any]]) -> int:
        """Estimate total tokens across a list of messages."""
        return sum(self.estimate_message_tokens(m) for m in messages)

    def trim_history(
        self,
        history: List[Dict[str, Any]],
        max_tokens: int = 0,
    ) -> List[Dict[str, Any]]:
        """Keep the most recent messages within budget without orphaning tool results."""
        budget = max_tokens if max_tokens > 0 else self.max_history_tokens
        if not history:
            return []

        kept_reversed: List[Dict[str, Any]] = []
        used_tokens = 0

        for msg in reversed(history):
            cost = self.estimate_message_tokens(msg)
            if kept_reversed and (used_tokens + cost > budget):
                break
            kept_reversed.append(msg)
            used_tokens += cost

        trimmed = list(reversed(kept_reversed))

        # Never start trimmed history with orphaned 'tool' messages
        while trimmed and trimmed[0].get("role") == "tool":
            trimmed.pop(0)

        return trimmed

    def cap_tool_output(self, output: str) -> str:
        """Truncate oversized tool output so a single tool call cannot flood context."""
        if len(output) <= self.max_tool_output_chars:
            return output
        omitted = len(output) - self.max_tool_output_chars
        return (
            output[: self.max_tool_output_chars]
            + f"\n... [output truncated: {omitted} chars omitted]"
        )
