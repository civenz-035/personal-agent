"""Core agent loop data models and live streaming events."""
from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from app.providers.base import ToolCall


AgentEventType = Literal[
    "run_started",
    "step_started",
    "token",
    "tool_call",
    "tool_result",
    "subagent_event",
    "mesh_complete",
    "awaiting_approval",
    "final_answer",
    "max_steps",
    "cancelled",
    "timeout",
    "error",
]


class AgentEvent(BaseModel):
    """Live monitoring event emitted during AgentLoop execution."""

    event: AgentEventType
    step_number: int = 0
    data: Dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_sse(self) -> str:
        """Format event as a Server-Sent Events (SSE) frame."""
        payload = json.dumps(self.model_dump(), ensure_ascii=False)
        return f"event: {self.event}\ndata: {payload}\n\n"


class ToolExecutionRecord(BaseModel):
    """Result of executing a single tool call during an agent step."""

    tool_call_id: str
    name: str
    output: str
    is_error: bool = False


class AgentStep(BaseModel):
    """Snapshot of a single Think -> Act -> Observe iteration."""

    step_number: int
    assistant_content: Optional[str] = None
    tool_calls: List[ToolCall] = Field(default_factory=list)
    tool_results: List[ToolExecutionRecord] = Field(default_factory=list)


class AgentResult(BaseModel):
    """Final or paused output returned by AgentLoop.run() / resume()."""

    answer: str
    stop_reason: Literal[
        "final_answer",
        "max_steps",
        "awaiting_approval",
        "cancelled",
        "timeout",
    ]
    total_steps: int
    model: str
    run_id: Optional[str] = None
    trace_id: Optional[str] = None
    usage: Dict[str, int] = Field(default_factory=dict)
    pending_tool_calls: List[ToolCall] = Field(default_factory=list)
    steps: List[AgentStep] = Field(default_factory=list)
    messages: List[Dict[str, Any]] = Field(default_factory=list)
