"""M7 - Web UI is served and tool metadata is exposed for the frontend."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_root_redirects_to_ui():
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/ui/"


def test_ui_index_is_served():
    response = client.get("/ui/")
    assert response.status_code == 200
    assert "Personal Agent Runtime" in response.text
    assert "/ui/js/app.js" in response.text
    assert "/ui/css/app.css" in response.text


def test_ui_assets_are_served():
    for path in ("/ui/css/app.css", "/ui/js/app.js"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.text.strip(), path


def test_health_endpoint_still_works():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_tools_endpoint_reports_risk_levels():
    response = client.get("/api/agent/tools")
    assert response.status_code == 200

    payload = response.json()
    assert payload["tools"] == [item["name"] for item in payload["tool_info"]]

    info = {item["name"]: item for item in payload["tool_info"]}
    assert info["read_file"]["risk_level"] == "read_only"
    assert info["write_file"]["risk_level"] == "write"
    assert info["run_command"]["risk_level"] == "dangerous"


class _ScriptedProvider:
    """Minimal provider that answers once, so the run route needs no proxy."""

    default_model = "scripted-model"

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return None

    async def complete(self, messages, tools=None, model=None, **kwargs):
        from app.providers.base import ProviderMessage, ProviderResponse

        return ProviderResponse(
            message=ProviderMessage(role="assistant", content="สวัสดี from test"),
            model=self.default_model,
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        )


def test_run_endpoint_returns_default_model(monkeypatch, tmp_path):
    from app.api.routes import agent as agent_routes

    monkeypatch.setattr(agent_routes, "BedrockMantleProvider", _ScriptedProvider)
    monkeypatch.setenv("SESSIONS_DB_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.setenv("TRACES_DB_PATH", str(tmp_path / "traces.db"))
    # Settings are cached; build the stores from explicit paths instead.
    monkeypatch.setattr(
        agent_routes, "SQLiteSessionStore", lambda: _isolated_session_store(tmp_path)
    )
    monkeypatch.setattr(
        agent_routes, "SQLiteTraceStore", lambda: _isolated_trace_store(tmp_path)
    )

    response = client.post(
        "/api/agent/run",
        json={
            "prompt": "hi",
            "session_id": "qa-test",
            "max_steps": 2,
            "enabled_tools": [],
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["answer"] == "สวัสดี from test"
    assert payload["model"] == "scripted-model"


def _isolated_session_store(tmp_path):
    from app.memory.store import SQLiteSessionStore

    return SQLiteSessionStore(db_path=tmp_path / "sessions.db")


def _isolated_trace_store(tmp_path):
    from app.observability.tracer import SQLiteTraceStore

    return SQLiteTraceStore(db_path=tmp_path / "traces.db")


def test_ui_remembers_settings_and_last_session():
    js = client.get("/ui/js/app.js").text
    assert "par_ui_prefs" in js
    assert "par_last_session" in js
    assert "restoreLastSession" in js
    assert "savePref" in js
