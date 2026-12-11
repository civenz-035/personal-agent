"""SQLite-backed store for paused agent runs awaiting Human-in-the-Loop approval."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field
from app.config import get_settings

from app.core.types import AgentStep
from app.providers.base import ToolCall

class PendingApproval(BaseModel):
    """Serialized state of a paused AgentLoop run."""

    run_id: str
    session_id: Optional[str] = None
    system_prompt: str
    workspace_context: str = ""
    memory_context: str = ""
    model: str
    max_steps: int
    current_step: int
    history_offset: int = 0
    allowed_tools: Optional[List[str]] = None
    enable_mesh: bool = False
    messages: List[Dict[str, Any]] = Field(default_factory=list)
    pending_tool_calls: List[ToolCall] = Field(default_factory=list)
    steps: List[AgentStep] = Field(default_factory=list)
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class SQLiteApprovalStore:
    """Persist paused agent runs so approvals survive server restarts."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else get_settings().approvals_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_approvals (
                    run_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def save(self, pending: PendingApproval) -> None:
        """Save or overwrite a pending approval record."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_approvals (run_id, session_id, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    payload_json = excluded.payload_json
                """,
                (
                    pending.run_id,
                    pending.session_id,
                    pending.model_dump_json(),
                    pending.created_at,
                ),
            )

    def get(self, run_id: str) -> Optional[PendingApproval]:
        """Load a pending approval by run_id, or None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM pending_approvals WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if not row:
            return None
        return PendingApproval.model_validate_json(row["payload_json"])

    def delete(self, run_id: str) -> bool:
        """Remove a pending approval after it has been resolved."""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM pending_approvals WHERE run_id = ?", (run_id,)
            )
            return cur.rowcount > 0

    def list_pending(self) -> List[Dict[str, Any]]:
        """List summary info for all pending approvals."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, session_id, payload_json, created_at FROM pending_approvals ORDER BY created_at DESC"
            ).fetchall()
        items: List[Dict[str, Any]] = []
        for row in rows:
            data = json.loads(row["payload_json"])
            items.append(
                {
                    "run_id": row["run_id"],
                    "session_id": row["session_id"],
                    "created_at": row["created_at"],
                    "pending_tool_calls": data.get("pending_tool_calls", []),
                }
            )
        return items
