"""Builtin tools for saving and searching cross-session long-term memory."""
from typing import List, Optional

from pydantic import BaseModel, Field

from app.memory.long_term import MemoryType, SQLiteMemoryStore
from app.security.policy import RiskLevel
from app.tools.base import BaseTool


class SaveMemoryArgs(BaseModel):
    """Arguments for saving a durable long-term memory."""

    content: str = Field(..., min_length=1, description="Concise fact, preference, or episodic summary to remember.")
    memory_type: MemoryType = Field(
        default="fact",
        description="Category of memory: 'fact', 'preference', or 'episodic'.",
    )
    tags: Optional[List[str]] = Field(
        default=None,
        description="Optional short keywords or topic tags for retrieval.",
    )
    importance: int = Field(
        default=5,
        ge=1,
        le=10,
        description="Importance score from 1 (low) to 10 (critical).",
    )


class SearchMemoryArgs(BaseModel):
    """Arguments for searching long-term memory."""

    query: str = Field(..., min_length=1, description="Keywords or question to search in long-term memory.")
    memory_type: Optional[MemoryType] = Field(
        default=None,
        description="Optional filter: 'fact', 'preference', or 'episodic'.",
    )
    limit: int = Field(default=5, ge=1, le=20, description="Maximum number of memories to return.")


class SaveMemoryTool(BaseTool):
    """Save a user fact, preference, or episodic summary to long-term memory."""

    name = "save_memory"
    description = (
        "Save a durable user fact, preference, or episodic summary to long-term "
        "memory so it persists across sessions."
    )
    args_schema = SaveMemoryArgs
    # Internal agent memory write; kept READ_ONLY so normal chat doesn't pause for HITL.
    risk_level = RiskLevel.READ_ONLY

    def __init__(
        self,
        memory_store: Optional[SQLiteMemoryStore] = None,
        session_id: Optional[str] = None,
    ) -> None:
        self._memory_store = memory_store or SQLiteMemoryStore()
        self._session_id = session_id

    async def run(
        self,
        content: str,
        memory_type: MemoryType = "fact",
        tags: Optional[List[str]] = None,
        importance: int = 5,
    ) -> str:
        item = self._memory_store.add(
            content=content,
            memory_type=memory_type,
            tags=tags,
            source_session_id=self._session_id,
            importance=importance,
        )
        return (
            f"Saved {item.memory_type} memory (id={item.id}, importance={item.importance}): "
            f"{item.content}"
        )


class SearchMemoryTool(BaseTool):
    """Search cross-session long-term memory using SQLite FTS5 keyword/BM25 search."""

    name = "search_memory"
    description = (
        "Search long-term memory for previously saved user facts, preferences, "
        "or episodic summaries."
    )
    args_schema = SearchMemoryArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, memory_store: Optional[SQLiteMemoryStore] = None) -> None:
        self._memory_store = memory_store or SQLiteMemoryStore()

    async def run(
        self,
        query: str,
        memory_type: Optional[MemoryType] = None,
        limit: int = 5,
    ) -> str:
        items = self._memory_store.search(
            query=query, limit=limit, memory_type=memory_type
        )
        if not items:
            return "No matching long-term memories found."
        return SQLiteMemoryStore.format_for_context(items, max_chars=3000)
