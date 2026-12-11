"""Tests for attaching workspace files as composer context."""
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.routes import workspace as workspace_route
from app.main import app

client = TestClient(app)


def _use_root(monkeypatch, root: Path) -> None:
    monkeypatch.setattr(
        workspace_route, "get_settings", lambda: SimpleNamespace(workspace_root=root)
    )


def test_read_workspace_file(tmp_path: Path, monkeypatch):
    _use_root(monkeypatch, tmp_path)
    (tmp_path / "notes.txt").write_text("hello context", encoding="utf-8")

    response = client.get("/api/agent/workspace/file", params={"path": "notes.txt"})

    assert response.status_code == 200
    data = response.json()
    assert data["path"] == "notes.txt"
    assert data["content"] == "hello context"
    assert data["truncated"] is False
    assert data["size"] == 13


def test_workspace_file_rejects_traversal(tmp_path: Path, monkeypatch):
    _use_root(monkeypatch, tmp_path)
    (tmp_path.parent / "secret.txt").write_text("nope", encoding="utf-8")

    response = client.get(
        "/api/agent/workspace/file", params={"path": "../secret.txt"}
    )

    assert response.status_code == 400


def test_workspace_file_missing_returns_404(tmp_path: Path, monkeypatch):
    _use_root(monkeypatch, tmp_path)

    response = client.get("/api/agent/workspace/file", params={"path": "missing.md"})

    assert response.status_code == 404


def test_workspace_file_truncates_large_files(tmp_path: Path, monkeypatch):
    _use_root(monkeypatch, tmp_path)
    (tmp_path / "big.log").write_text("x" * 70000, encoding="utf-8")

    response = client.get("/api/agent/workspace/file", params={"path": "big.log"})

    assert response.status_code == 200
    data = response.json()
    assert data["truncated"] is True
    assert len(data["content"]) == workspace_route.MAX_ATTACH_BYTES
