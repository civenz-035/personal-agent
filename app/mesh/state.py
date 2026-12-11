"""Shared state blackboard and tool for Multi-Agent Mesh workflows (M15)."""
from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.security.policy import RiskLevel
from app.tools.base import BaseTool


class BlackboardEntry(BaseModel):
    """Audit log entry for a shared state update."""

    key: str
    value: Any
    author: str
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class MeshBlackboard:
    """In-memory shared state & event log scoped to a single multi-agent workflow."""

    def __init__(self, initial_state: Optional[Dict[str, Any]] = None) -> None:
        self._state: Dict[str, Any] = dict(initial_state or {})
        self._history: List[BlackboardEntry] = []

    def set(self, key: str, value: Any, author: str = "coordinator") -> None:
        cleaned = (key or "").strip()
        if not cleaned:
            raise ValueError("Blackboard key must not be empty.")
        self._state[cleaned] = value
        self._history.append(
            BlackboardEntry(key=cleaned, value=value, author=author)
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self._state.get(key, default)

    def snapshot(self) -> Dict[str, Any]:
        return dict(self._state)

    def history(self) -> List[BlackboardEntry]:
        return list(self._history)


class SharedStateArgs(BaseModel):
    """Arguments for reading or writing shared workflow state."""

    action: Literal["get", "set", "list"] = Field(
        ..., description="Operation: 'get', 'set', or 'list'."
    )
    key: Optional[str] = Field(
        default=None, description="Key name (required for 'get' and 'set')."
    )
    value: Optional[Any] = Field(
        default=None, description="Value to store (used for 'set')."
    )


class SharedStateTool(BaseTool):
    """Read or write shared state on the MeshBlackboard across subagents."""

    name = "mesh_state"
    description = (
        "Read or write shared workflow state so parallel subagents and the "
        "coordinator can exchange intermediate findings."
    )
    args_schema = SharedStateArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, blackboard: MeshBlackboard, author: str = "agent") -> None:
        self._blackboard = blackboard
        self._author = author

    async def run(
        self,
        action: str,
        key: Optional[str] = None,
        value: Optional[Any] = None,
    ) -> str:
        if action == "list":
            snap = self._blackboard.snapshot()
            return json.dumps(snap, ensure_ascii=False) if snap else "{}"
        if not key or not key.strip():
            return f"Error: 'key' is required for action '{action}'."
        if action == "get":
            val = self._blackboard.get(key.strip())
            if val is None:
                return f"Key '{key}' is not set."
            return json.dumps(val, ensure_ascii=False) if not isinstance(val, str) else val
        if action == "set":
            self._blackboard.set(key.strip(), value, author=self._author)
            return f"Set '{key.strip()}' in shared mesh state."
        return f"Error: unsupported action '{action}'."
