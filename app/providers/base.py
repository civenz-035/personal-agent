"""Base LLM provider interface and normalized response models."""
from abc import ABC, abstractmethod
import json
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ToolCall(BaseModel):
    """Normalized representation of a tool call requested by an LLM."""

    id: str
    name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_openai_tool_call(cls, raw_call: Dict[str, Any]) -> "ToolCall":
        """Parse an OpenAI-compatible tool_call dict into a ToolCall."""
        func = raw_call.get("function", {})
        raw_args = func.get("arguments", "{}")
        if isinstance(raw_args, dict):
            parsed_args = raw_args
        elif isinstance(raw_args, str):
            try:
                parsed = json.loads(raw_args) if raw_args.strip() else {}
                parsed_args = parsed if isinstance(parsed, dict) else {"raw": parsed}
            except json.JSONDecodeError:
                parsed_args = {"_raw_invalid_json": raw_args}
        else:
            parsed_args = {}

        return cls(
            id=raw_call.get("id", ""),
            name=func.get("name", ""),
            arguments=parsed_args,
        )

    def to_openai_dict(self) -> Dict[str, Any]:
        """Serialize back to OpenAI-compatible tool_call dict for message history."""
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": json.dumps(self.arguments),
            },
        }


class ProviderMessage(BaseModel):
    """Normalized assistant/user/tool message."""

    role: str
    content: Optional[str] = None
    tool_calls: List[ToolCall] = Field(default_factory=list)
    tool_call_id: Optional[str] = None
    name: Optional[str] = None

    def to_openai_dict(self) -> Dict[str, Any]:
        """Convert to OpenAI-compatible message dictionary."""
        msg: Dict[str, Any] = {"role": self.role}
        if self.content is not None:
            msg["content"] = self.content
        if self.tool_calls:
            msg["tool_calls"] = [tc.to_openai_dict() for tc in self.tool_calls]
        if self.tool_call_id is not None:
            msg["tool_call_id"] = self.tool_call_id
        if self.name is not None:
            msg["name"] = self.name
        return msg


class ProviderResponse(BaseModel):
    """Normalized response returned by any BaseProvider implementation."""

    message: ProviderMessage
    model: str
    finish_reason: Optional[str] = None
    usage: Dict[str, Any] = Field(default_factory=dict)
    raw: Optional[Dict[str, Any]] = None


class BaseProvider(ABC):
    """Abstract base class for model-independent LLM providers."""

    default_model: str = ""

    async def __aenter__(self) -> "BaseProvider":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        return None

    @abstractmethod
    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        """Send messages (and optional tool schemas) and return a normalized response."""
        raise NotImplementedError
