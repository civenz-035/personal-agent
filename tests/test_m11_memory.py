"""Tests for M11: Long-term Memory (SQLiteMemoryStore, FTS5 search, tools, auto-recall, API)."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import pytest

from app.config import get_settings
from app.main import app
from app.memory import SQLiteMemoryStore
from app.providers.base import BaseProvider, ProviderMessage, ProviderResponse, ToolCall
from app.tools.builtin import SaveMemoryTool, SearchMemoryTool, create_default_registry


class ScriptedProvider(BaseProvider):
    """Deterministic scripted provider for testing tool calls and auto-recall."""

    def __init__(self, responses: List[ProviderResponse]) -> None:
        self._responses = list(responses)
        self.calls: List[List[Dict[str, Any]]] = []

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> ProviderResponse:
        self.calls.append(messages)
        return self._responses.pop(0)


def test_long_term_memory_crud_and_fts5_search(tmp_path: Path):
    store = SQLiteMemoryStore(db_path=tmp_path / "memory.db")

    pref = store.add(
        content="User prefers concise Thai engineering answers with metric units.",
        memory_type="preference",
        tags=["language", "units"],
        importance=9,
    )
    fact = store.add(
        content="Primary project uses FastAPI and SQLite on Python 3.9.",
        memory_type="fact",
        tags=["python", "stack"],
        importance=7,
    )
    epi = store.add(
        content="Completed M10 context engineering and verified 63 unit tests.",
        memory_type="episodic",
        source_session_id="sess-10",
        importance=6,
    )

    assert store.get(pref.id) is not None
    assert len(store.list_memories()) == 3
    assert len(store.list_memories(memory_type="preference")) == 1

    # FTS5 search with punctuation-heavy user prompt should not raise syntax errors
    hits = store.search("What Python stack / SQLite version?!")
    assert any(h.id == fact.id for h in hits)

    # Type-filtered search
    pref_hits = store.search("concise metric", memory_type="preference")
    assert len(pref_hits) == 1
    assert pref_hits[0].id == pref.id

    # Delete removes from both primary and FTS5 tables
    assert store.delete(epi.id) is True
    assert store.get(epi.id) is None
    assert store.search("M10") == []
    assert not any(h.id == epi.id for h in store.search("M10 context engineering"))

    # Bounded formatting
    formatted = SQLiteMemoryStore.format_for_context([pref, fact], max_chars=90)
    assert len(formatted) <= 90
    assert "[preference]" in formatted


def test_long_term_memory_validation(tmp_path: Path):
    store = SQLiteMemoryStore(db_path=tmp_path / "memory.db")
    with pytest.raises(ValueError):
        store.add("   ")
    with pytest.raises(ValueError):
        store.add("valid", memory_type="unknown_type")


def test_save_and_search_memory_tools(tmp_path: Path):
    store = SQLiteMemoryStore(db_path=tmp_path / "memory.db")
    save_tool = SaveMemoryTool(memory_store=store, session_id="s-1")
    search_tool = SearchMemoryTool(memory_store=store)

    save_out = asyncio.run(
        save_tool.invoke(
            {
                "content": "User's favorite structural code is ACI 318.",
                "memory_type": "fact",
                "tags": ["civil", "aci"],
                "importance": 8,
            }
        )
    )
    assert "Saved fact memory" in save_out

    search_out = asyncio.run(search_tool.invoke({"query": "ACI 318"}))
    assert "ACI 318" in search_out

    empty_out = asyncio.run(search_tool.invoke({"query": "nonexistent_xyz_token"}))
    assert "No matching" in empty_out

    registry = create_default_registry(workspace_root=tmp_path, memory_store=store)
    assert "save_memory" in registry.list_tools()
    assert "search_memory" in registry.list_tools()


def test_cross_session_auto_recall_in_api_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    monkeypatch.setenv("SESSIONS_DB_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.setenv("TRACES_DB_PATH", str(tmp_path / "traces.db"))
    monkeypatch.setenv("APPROVALS_DB_PATH", str(tmp_path / "approvals.db"))
    get_settings.cache_clear()

    recorded_calls: List[List[Dict[str, Any]]] = []

    class FakeBedrockMantleProvider(ScriptedProvider):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            if not recorded_calls:
                # Session 1: save_memory tool call -> final answer
                responses = [
                    ProviderResponse(
                        message=ProviderMessage(
                            role="assistant",
                            content=None,
                            tool_calls=[
                                ToolCall(
                                    id="tc_mem_1",
                                    name="save_memory",
                                    arguments={
                                        "content": "User prefers metric kN/m2 units for structural reports.",
                                        "memory_type": "preference",
                                        "tags": ["units", "structural"],
                                        "importance": 9,
                                    },
                                )
                            ],
                        ),
                        model="fixture",
                    ),
                    ProviderResponse(
                        message=ProviderMessage(role="assistant", content="Noted your preference."),
                        model="fixture",
                    ),
                ]
            else:
                # Session 2: should receive recalled memory in system prompt
                responses = [
                    ProviderResponse(
                        message=ProviderMessage(role="assistant", content="Using kN/m2."),
                        model="fixture",
                    )
                ]
            super().__init__(responses)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            recorded_calls.extend(self.calls)

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", FakeBedrockMantleProvider)
    client = TestClient(app)

    # Session 1 saves preference via tool
    r1 = client.post(
        "/api/agent/run",
        json={"prompt": "Remember that I prefer metric kN/m2 units.", "session_id": "sess-a"},
    )
    assert r1.status_code == 200
    assert r1.json()["answer"] == "Noted your preference."

    # Session 2 (brand new session_id) asks about structural units -> auto-recalled!
    r2 = client.post(
        "/api/agent/run",
        json={"prompt": "What units should we use for structural reports?", "session_id": "sess-b"},
    )
    assert r2.status_code == 200
    assert r2.json()["answer"] == "Using kN/m2."

    session2_system = recorded_calls[-1][0]["content"]
    assert "## Memory" in session2_system
    assert "metric kN/m2 units" in session2_system
    get_settings.cache_clear()


def test_memory_http_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    get_settings.cache_clear()
    client = TestClient(app)

    create_resp = client.post(
        "/api/memory",
        json={
            "content": "Office Tailscale node is window.",
            "memory_type": "fact",
            "tags": ["infra"],
            "importance": 8,
        },
    )
    assert create_resp.status_code == 200
    mem_id = create_resp.json()["memory"]["id"]

    list_resp = client.get("/api/memory")
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1

    search_resp = client.get("/api/memory", params={"q": "Tailscale"})
    assert search_resp.status_code == 200
    assert search_resp.json()["count"] == 1
    assert search_resp.json()["memories"][0]["id"] == mem_id

    del_resp = client.delete(f"/api/memory/{mem_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    missing_resp = client.delete(f"/api/memory/{mem_id}")
    assert missing_resp.status_code == 404
    get_settings.cache_clear()
