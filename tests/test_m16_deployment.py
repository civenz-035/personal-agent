"""Tests for M16: Production Deployment (Config validation, graceful shutdown, lifespan)."""
import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import AppSettings, get_settings, validate_settings
from app.core.lifecycle import RunManager
from app.main import app


def test_validate_settings_production_requires_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("PAR_API_TOKEN", raising=False)
    monkeypatch.setenv("SESSIONS_DB_PATH", str(tmp_path / "data" / "sessions.db"))
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "data" / "memory.db"))
    monkeypatch.setenv("APPROVALS_DB_PATH", str(tmp_path / "data" / "approvals.db"))
    monkeypatch.setenv("TRACES_DB_PATH", str(tmp_path / "data" / "traces.db"))
    monkeypatch.setenv("MCP_SERVERS_PATH", str(tmp_path / "data" / "mcp_servers.json"))

    cfg = AppSettings.from_env()
    with pytest.raises(ValueError, match="PAR_API_TOKEN"):
        validate_settings(cfg)

    monkeypatch.setenv("PAR_API_TOKEN", "prod-secret-token")
    valid_cfg = validate_settings(AppSettings.from_env())
    assert valid_cfg.api_auth_token == "prod-secret-token"
    assert (tmp_path / "data").is_dir()


def test_validate_settings_rejects_invalid_url_and_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_ENV", "development")
    # BEDROCK_PROXY_URL is a legacy alias that wins over MODEL_BASE_URL.
    monkeypatch.delenv("BEDROCK_PROXY_URL", raising=False)
    monkeypatch.setenv("MODEL_BASE_URL", "ftp://invalid-proxy")
    with pytest.raises(ValueError, match="MODEL_BASE_URL"):
        validate_settings(AppSettings.from_env())

    monkeypatch.setenv("MODEL_BASE_URL", "http://127.0.0.1:4098")
    monkeypatch.setenv("APP_PORT", "70000")
    with pytest.raises(ValueError, match="APP_PORT"):
        validate_settings(AppSettings.from_env())


def test_run_manager_graceful_shutdown():
    async def _run():
        mgr = RunManager()
        cancel_event = asyncio.Event()

        async def _long_task():
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                return "cancelled"

        task = asyncio.create_task(_long_task())
        mgr.register("r1", task, cancel_event, session_id="s1")
        assert len(mgr.list_active()) == 1

        drained = await mgr.shutdown(timeout_sec=2.0)
        assert drained == 1
        assert cancel_event.is_set()
        assert task.done()
        assert mgr.list_active() == []

    asyncio.run(_run())


def test_fastapi_lifespan_startup_and_shutdown(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
    get_settings.cache_clear()


def test_workspace_root_expands_home_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # systemd EnvironmentFile passes `$HOME` literally, so the app must expand it.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_ROOT", "$HOME/work")

    cfg = AppSettings.from_env()
    assert cfg.workspace_root == (tmp_path / "work").resolve()

    monkeypatch.setenv("WORKSPACE_ROOT", "~/work2")
    cfg_tilde = AppSettings.from_env()
    assert cfg_tilde.workspace_root == (tmp_path / "work2").resolve()
