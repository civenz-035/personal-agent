"""Structured run tracing and SQLite trace storage."""
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field
from app.config import get_settings

logger = logging.getLogger("personal_agent.observability")


class StepTrace(BaseModel):
    """Telemetry for a single AgentLoop step."""

    step_number: int
    llm_latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    tool_calls: List[str] = Field(default_factory=list)
    tool_errors: int = 0
    tool_latency_ms: float = 0.0


class RunTrace(BaseModel):
    """End-to-end telemetry for a single AgentLoop run or resume."""

    trace_id: str
    session_id: Optional[str] = None
    model: str
    stop_reason: str
    total_steps: int
    total_latency_ms: float
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    steps: List[StepTrace] = Field(default_factory=list)
    error: Optional[str] = None
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class SQLiteTraceStore:
    """Persist structured RunTrace records in SQLite for post-run inspection."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else get_settings().traces_db_path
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
                CREATE TABLE IF NOT EXISTS traces (
                    trace_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    model TEXT NOT NULL,
                    stop_reason TEXT NOT NULL,
                    total_steps INTEGER NOT NULL,
                    total_latency_ms REAL NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_traces_created_at ON traces(created_at DESC)"
            )

    def save(self, trace: RunTrace) -> None:
        """Persist a RunTrace and emit a structured JSON log line."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO traces (
                    trace_id, session_id, model, stop_reason, total_steps,
                    total_latency_ms, total_tokens, payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trace_id) DO UPDATE SET
                    stop_reason = excluded.stop_reason,
                    total_steps = excluded.total_steps,
                    total_latency_ms = excluded.total_latency_ms,
                    total_tokens = excluded.total_tokens,
                    payload_json = excluded.payload_json
                """,
                (
                    trace.trace_id,
                    trace.session_id,
                    trace.model,
                    trace.stop_reason,
                    trace.total_steps,
                    trace.total_latency_ms,
                    trace.total_tokens,
                    trace.model_dump_json(),
                    trace.created_at,
                ),
            )
        logger.info(
            json.dumps(
                {
                    "event": "agent_run_trace",
                    "trace_id": trace.trace_id,
                    "session_id": trace.session_id,
                    "model": trace.model,
                    "stop_reason": trace.stop_reason,
                    "total_steps": trace.total_steps,
                    "total_latency_ms": round(trace.total_latency_ms, 2),
                    "total_tokens": trace.total_tokens,
                }
            )
        )

    def get(self, trace_id: str) -> Optional[RunTrace]:
        """Fetch a single RunTrace by trace_id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM traces WHERE trace_id = ?",
                (trace_id,),
            ).fetchone()
        if not row:
            return None
        return RunTrace.model_validate_json(row["payload_json"])

    def list_recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        """List recent trace summaries."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT trace_id, session_id, model, stop_reason, total_steps,
                       total_latency_ms, total_tokens, created_at
                FROM traces
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
