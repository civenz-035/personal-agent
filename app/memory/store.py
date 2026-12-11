"""SQLite-backed session store for persistent multi-turn agent memory."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional
from app.config import get_settings

class SQLiteSessionStore:
    """Persist and retrieve OpenAI-compatible conversation history per session_id."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else get_settings().sessions_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT,
                    tool_calls_json TEXT,
                    tool_call_id TEXT,
                    name TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_messages_session_seq
                ON messages(session_id, seq);

                CREATE TABLE IF NOT EXISTS session_models (
                    session_id TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_history(self, session_id: str) -> List[Dict[str, Any]]:
        """Load ordered conversation history for a session."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content, tool_calls_json, tool_call_id, name
                FROM messages
                WHERE session_id = ?
                ORDER BY seq ASC, id ASC
                """,
                (session_id,),
            ).fetchall()

        history: List[Dict[str, Any]] = []
        for row in rows:
            msg: Dict[str, Any] = {"role": row["role"]}
            if row["content"] is not None:
                msg["content"] = row["content"]
            if row["tool_calls_json"]:
                msg["tool_calls"] = json.loads(row["tool_calls_json"])
            if row["tool_call_id"] is not None:
                msg["tool_call_id"] = row["tool_call_id"]
            if row["name"] is not None:
                msg["name"] = row["name"]
            history.append(msg)
        return history

    def append_messages(
        self, session_id: str, messages: List[Dict[str, Any]]
    ) -> None:
        """Append new messages to a session, creating the session if needed."""
        if not messages:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (session_id, created_at, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (session_id, now, now),
            )
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            next_seq = (row["max_seq"] if row else 0) + 1

            for offset, msg in enumerate(messages):
                tool_calls = msg.get("tool_calls")
                conn.execute(
                    """
                    INSERT INTO messages (
                        session_id, seq, role, content, tool_calls_json,
                        tool_call_id, name, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        next_seq + offset,
                        msg["role"],
                        msg.get("content"),
                        json.dumps(tool_calls) if tool_calls else None,
                        msg.get("tool_call_id"),
                        msg.get("name"),
                        now,
                    ),
                )

    def list_sessions(self) -> List[Dict[str, Any]]:
        """List all sessions with message counts and timestamps."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.session_id, s.created_at, s.updated_at,
                       COUNT(m.id) AS message_count
                FROM sessions s
                LEFT JOIN messages m ON s.session_id = m.session_id
                GROUP BY s.session_id
                ORDER BY s.updated_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def clear_session(self, session_id: str) -> bool:
        """Delete a session and all of its messages. Returns True if existed."""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM sessions WHERE session_id = ?", (session_id,)
            )
            return cur.rowcount > 0

    def get_session_model(self, session_id: str) -> Optional[str]:
        """Return the per-session model override, or None if using default."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT model FROM session_models WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return str(row["model"]) if row else None

    def set_session_model(self, session_id: str, model: Optional[str]) -> None:
        """Persist or clear a per-session model override."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if not model or not model.strip():
                conn.execute(
                    "DELETE FROM session_models WHERE session_id = ?",
                    (session_id,),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO session_models (session_id, model, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        model = excluded.model,
                        updated_at = excluded.updated_at
                    """,
                    (session_id, model.strip(), now),
                )
