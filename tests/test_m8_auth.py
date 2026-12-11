"""Tests for M8: Authentication & Authorization (Bearer/API-Key + RBAC)."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_open_local_dev_mode_when_no_tokens_configured(monkeypatch):
    monkeypatch.delenv("PAR_API_TOKEN", raising=False)
    monkeypatch.delenv("PAR_READONLY_TOKEN", raising=False)

    status_resp = client.get("/api/auth/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["auth_required"] is False

    tools_resp = client.get("/api/agent/tools")
    assert tools_resp.status_code == 200


def test_auth_required_blocks_missing_and_invalid_tokens(monkeypatch):
    monkeypatch.setenv("PAR_API_TOKEN", "secret-admin-123")
    monkeypatch.delenv("PAR_READONLY_TOKEN", raising=False)

    # Public endpoints remain accessible
    assert client.get("/api/health").status_code == 200
    status_resp = client.get("/api/auth/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["auth_required"] is True

    # Missing token -> 401
    r_missing = client.get("/api/agent/tools")
    assert r_missing.status_code == 401
    assert r_missing.headers.get("www-authenticate") == "Bearer"

    # Wrong token -> 401
    r_wrong = client.get(
        "/api/agent/tools",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r_wrong.status_code == 401

    # Valid Bearer token -> 200
    r_bearer = client.get(
        "/api/agent/tools",
        headers={"Authorization": "Bearer secret-admin-123"},
    )
    assert r_bearer.status_code == 200

    # Valid X-API-Key header -> 200
    r_apikey = client.get(
        "/api/agent/traces",
        headers={"X-API-Key": "secret-admin-123"},
    )
    assert r_apikey.status_code == 200


def test_rbac_readonly_token_allows_reads_and_blocks_admin_mutations(monkeypatch):
    monkeypatch.setenv("PAR_API_TOKEN", "admin-secret")
    monkeypatch.setenv("PAR_READONLY_TOKEN", "reader-secret")

    reader_headers = {"Authorization": "Bearer reader-secret"}
    admin_headers = {"Authorization": "Bearer admin-secret"}

    # Reader can access read-only endpoints
    assert client.get("/api/agent/tools", headers=reader_headers).status_code == 200
    assert client.get("/api/agent/traces", headers=reader_headers).status_code == 200
    assert client.get("/api/agent/sessions", headers=reader_headers).status_code == 200
    assert client.get("/api/agent/approvals", headers=reader_headers).status_code == 200
    assert client.get("/api/agent/mesh", headers=reader_headers).status_code == 200

    # Reader is forbidden (403) on execution & mutation endpoints
    assert (
        client.post(
            "/api/agent/run",
            json={"prompt": "hi"},
            headers=reader_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/agent/run/stream",
            json={"prompt": "hi"},
            headers=reader_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/agent/approvals/nonexistent",
            json={"approved": True},
            headers=reader_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            "/api/agent/sessions/nonexistent",
            headers=reader_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/chat",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=reader_headers,
        ).status_code
        == 403
    )

    # Admin passes RBAC check (hits 404 on nonexistent approval instead of 403)
    assert (
        client.post(
            "/api/agent/approvals/nonexistent",
            json={"approved": True},
            headers=admin_headers,
        ).status_code
        == 404
    )
