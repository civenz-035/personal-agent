"""SQLite-backed long-term memory store with FTS5 full-text search (M11)."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.config import get_settings

MemoryType = Literal["fact", "preference", "episodic"]

_VALID_MEMORY_TYPES = {"fact", "preference", "episodic"}
_FTS_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


class MemoryItem(BaseModel):
    """A durable long-term memory record (user fact, preference, or episodic summary)."""

    id: str
    memory_type: MemoryType = "fact"
    content: str
    tags: List[str] = Field(default_factory=list)
    source_session_id: Optional[str] = None
    importance: int = Field(default=5, ge=1, le=10)
    created_at: str
    updated_at: str


def _sanitize_fts_query(query: str) -> str:
    """Convert arbitrary user text into a safe FTS5 OR query of quoted tokens."""
    tokens = _FTS_TOKEN_RE.findall(query or "")
    if not tokens:
        return ""
    # Deduplicate while preserving order so repeated words don't skew OR matching.
    unique_tokens = list(dict.fromkeys(tokens))
    return " OR ".join(f'"{tok}"' for tok in unique_tokens)


class SQLiteMemoryStore:
    """Persist and search cross-session long-term memories using SQLite FTS5."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else get_settings().memory_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    memory_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    source_session_id TEXT,
                    importance INTEGER NOT NULL DEFAULT 5,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_memories_type_updated
                ON memories(memory_type, updated_at DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    id UNINDEXED,
                    memory_type,
                    content,
                    tags,
                    tokenize='unicode61'
                );
                """
            )

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> MemoryItem:
        return MemoryItem(
            id=row["id"],
            memory_type=row["memory_type"],
            content=row["content"],
            tags=json.loads(row["tags_json"] or "[]"),
            source_session_id=row["source_session_id"],
            importance=row["importance"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _normalize_type(memory_type: str) -> MemoryType:
        if memory_type not in _VALID_MEMORY_TYPES:
            raise ValueError(
                f"Invalid memory_type '{memory_type}'. Must be one of: {sorted(_VALID_MEMORY_TYPES)}"
            )
        return memory_type  # type: ignore[return-value]

    def add(
        self,
        content: str,
        memory_type: str = "fact",
        tags: Optional[List[str]] = None,
        source_session_id: Optional[str] = None,
        importance: int = 5,
    ) -> MemoryItem:
        """Store a new long-term memory item and index it in FTS5."""
        cleaned = (content or "").strip()
        if not cleaned:
            raise ValueError("Memory content must not be empty.")
        norm_type = self._normalize_type(memory_type)
        norm_tags = [str(t).strip() for t in (tags or []) if str(t).strip()]
        clamped_importance = max(1, min(10, int(importance)))
        now = datetime.now(timezone.utc).isoformat()
        item_id = uuid4().hex

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (
                    id, memory_type, content, tags_json,
                    source_session_id, importance, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    norm_type,
                    cleaned,
                    json.dumps(norm_tags, ensure_ascii=False),
                    source_session_id,
                    clamped_importance,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO memories_fts (id, memory_type, content, tags)
                VALUES (?, ?, ?, ?)
                """,
                (item_id, norm_type, cleaned, " ".join(norm_tags)),
            )

        return MemoryItem(
            id=item_id,
            memory_type=norm_type,
            content=cleaned,
            tags=norm_tags,
            source_session_id=source_session_id,
            importance=clamped_importance,
            created_at=now,
            updated_at=now,
        )

    def get(self, memory_id: str) -> Optional[MemoryItem]:
        """Fetch a single memory item by ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE id = ?", (memory_id,)
            ).fetchone()
        return self._row_to_item(row) if row is not None else None

    def list_memories(
        self, memory_type: Optional[str] = None, limit: int = 50
    ) -> List[MemoryItem]:
        """List stored memories ordered by most recently updated."""
        safe_limit = max(1, min(200, int(limit)))
        with self._connect() as conn:
            if memory_type is not None:
                norm_type = self._normalize_type(memory_type)
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE memory_type = ?
                    ORDER BY updated_at DESC, importance DESC
                    LIMIT ?
                    """,
                    (norm_type, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    ORDER BY updated_at DESC, importance DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [self._row_to_item(row) for row in rows]

    def search(
        self,
        query: str,
        limit: int = 5,
        memory_type: Optional[str] = None,
    ) -> List[MemoryItem]:
        """Search memories using FTS5 BM25 ranking with optional type filter."""
        safe_limit = max(1, min(50, int(limit)))
        fts_query = _sanitize_fts_query(query)
        if not fts_query:
            return []

        norm_type = self._normalize_type(memory_type) if memory_type is not None else None
        with self._connect() as conn:
            if norm_type is not None:
                rows = conn.execute(
                    """
                    SELECT m.*, bm25(memories_fts) AS rank
                    FROM memories_fts
                    JOIN memories m ON m.id = memories_fts.id
                    WHERE memories_fts MATCH ? AND m.memory_type = ?
                    ORDER BY rank ASC, m.importance DESC, m.updated_at DESC
                    LIMIT ?
                    """,
                    (fts_query, norm_type, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT m.*, bm25(memories_fts) AS rank
                    FROM memories_fts
                    JOIN memories m ON m.id = memories_fts.id
                    WHERE memories_fts MATCH ?
                    ORDER BY rank ASC, m.importance DESC, m.updated_at DESC
                    LIMIT ?
                    """,
                    (fts_query, safe_limit),
                ).fetchall()
        return [self._row_to_item(row) for row in rows]

    def delete(self, memory_id: str) -> bool:
        """Delete a memory item from both primary and FTS5 tables."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            conn.execute("DELETE FROM memories_fts WHERE id = ?", (memory_id,))
            return cur.rowcount > 0

    def clear(self, memory_type: Optional[str] = None) -> int:
        """Delete all memories (or all of a given type). Returns deleted count."""
        with self._connect() as conn:
            if memory_type is not None:
                norm_type = self._normalize_type(memory_type)
                cur = conn.execute(
                    "DELETE FROM memories WHERE memory_type = ?", (norm_type,)
                )
                conn.execute(
                    "DELETE FROM memories_fts WHERE memory_type = ?", (norm_type,)
                )
            else:
                cur = conn.execute("DELETE FROM memories")
                conn.execute("DELETE FROM memories_fts")
            return cur.rowcount

    @staticmethod
    def format_for_context(
        items: List[MemoryItem], max_chars: int = 2000
    ) -> str:
        """Format recalled memory items into a bounded bullet list for system prompt."""
        if not items or max_chars <= 0:
            return ""
        lines: List[str] = []
        total_chars = 0
        for item in items:
            tag_suffix = f" (tags: {', '.join(item.tags)})" if item.tags else ""
            line = f"- [{item.memory_type}] {item.content}{tag_suffix}"
            added_len = len(line) + (1 if lines else 0)
            if lines and total_chars + added_len > max_chars:
                break
            if not lines and len(line) > max_chars:
                lines.append(line[:max_chars])
                break
            lines.append(line)
            total_chars += added_len
        return "\n".join(lines)
